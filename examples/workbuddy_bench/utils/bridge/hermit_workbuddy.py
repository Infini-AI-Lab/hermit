"""Installed in the Harbor interpreter only. Leave Tencent's scoring policies intact."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from workbuddy_bench.judge import CompositeVerifier


class _Sync:
    """Request an explicit result transfer even on Docker Desktop mounts."""
    capabilities = SimpleNamespace(mounted=False)

    def __init__(self, environment):
        self.environment = environment

    def __getattr__(self, name):
        return getattr(self.environment, name)

    async def download_dir(self, source_dir, target_dir):
        if str(source_dir).rstrip("/") != "/logs/verifier":
            return await self.environment.download_dir(source_dir=source_dir, target_dir=target_dir)
        with TemporaryDirectory() as tmp:
            await self.environment.download_dir(source_dir=source_dir, target_dir=Path(tmp))
            # Web reads raw_reward.json and evidence/eval-report.json before
            # writing its final score. Transfer the complete verifier tree.
            target = Path(target_dir)
            target.mkdir(parents=True, exist_ok=True)
            for path in sorted(Path(tmp).rglob("*")):
                rel = path.relative_to(tmp)
                if path.is_symlink():
                    raise ValueError("unexpected verifier link")
                dest = target / rel
                for part in (dest, *dest.parents):
                    if part == target.parent:
                        break
                    if part.is_symlink():
                        raise ValueError("unexpected verifier link")
                if path.is_dir():
                    dest.mkdir(parents=True, exist_ok=True)
                elif path.is_file():
                    data = path.read_bytes()
                    if not dest.exists() or dest.read_bytes() != data:
                        with TemporaryDirectory(dir=dest.parent) as stage:
                            staged = Path(stage) / "result"
                            staged.write_bytes(data)
                            os.replace(staged, dest)
                else:
                    raise ValueError("unexpected verifier file type")


class WorkBuddyVerifier(CompositeVerifier):
    async def verify(self):
        if self.task.paths.task_dir.resolve().parent.parent.name in {
            "wb-bench-web-v1.0", "wb-bench-office-v1.0"
        }:
            route = {**(self.verifier_env or {}), **(self.override_env or {})}
            if not all(route.get("WORKBUDDY_VERIFIER_LLM_" + key) for key in ("MODEL", "API_KEY", "BASE_URL")):
                raise RuntimeError("A verifier-only WorkBuddy judge proxy is required")
        environment = self.environment
        self.environment = _Sync(environment)
        try:
            result = await super().verify()
        finally:
            self.environment = environment
        report = json.loads((self.trial_paths.verifier_dir / "score.json").read_text())
        statuses = [report.get("test_status")]
        for field in ("judges", "verdicts"):
            statuses.extend(item.get("status") for item in report.get(field, []))
        if "judge_error" in statuses:
            raise RuntimeError("WorkBuddy judge_error: no reliable reward")
        for stage in (report.get('diagnostics') or {}).get('stages', []):
            if (stage.get('name') in ('llm_judge', 'agent_judge')
                    and not stage.get('skipped') and stage.get('exit_code', 0) != 0):
                raise RuntimeError('WorkBuddy model judge failed: no reliable reward')
        if "build_error" in statuses:
            result.rewards["wb_build_error"] = 1
        return result
