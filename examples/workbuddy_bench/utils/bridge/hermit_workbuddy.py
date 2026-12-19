"""Installed in the Harbor interpreter only. Leave Tencent's scoring policies intact."""
import json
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
            for name in ("score.json", "reward.json"):
                path = Path(tmp) / name
                if path.is_file() and not path.is_symlink():
                    dest = Path(target_dir) / name
                    if dest.is_symlink():
                        raise ValueError("unexpected verifier link")
                    data = path.read_bytes()
                    json.loads(data)
                    if not dest.exists() or dest.read_bytes() != data:
                        dest.write_bytes(data)


class WorkBuddyVerifier(CompositeVerifier):
    async def verify(self):
        if self.task.paths.task_dir.resolve().parent.parent.name in {
            "wb-bench-web-v1.0", "wb-bench-office-v1.0"
        }:
            route = {**self.verifier_env, **self.override_env}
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
        if "build_error" in statuses:
            result.rewards["wb_build_error"] = 1
        return result
