"""Installed in the Harbor interpreter only. Leave Tencent's scoring policies intact."""
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from workbuddy_bench.judge import CompositeVerifier


# Compatibility repairs for the pinned release's unbounded test dependencies.
# Install only after acting, and only for the affected task; keep patches and
# assertions unchanged. See VALIDATION.md for reference/frozen-patch replays.
_VERIFIER_DEPENDENCIES = {
    "bug_fix-medium-incorrect_linenos_on_fstring": "pytest==8.3.4 pytest-xdist==3.6.1",
    "feature-medium-add_support_for_dependencies": "pytest==7.4.4 anyio==3.7.1 trio==0.22.2",
}
_PATCH_SNAPSHOT_TASKS = {
    "bug_fix-medium-incorrect_linenos_on_fstring",
    "feature-hard-fallback_signers_and_switch",
    "feature-medium-add_support_for_dependencies",
}


class _Sync:
    """Request an explicit result transfer even on Docker Desktop mounts."""
    capabilities = SimpleNamespace(mounted=False)

    def __init__(self, environment, *, snapshot_patch=False):
        self.environment = environment
        self.snapshot_patch = snapshot_patch

    def __getattr__(self, name):
        return getattr(self.environment, name)

    async def exec(self, command, **kwargs):
        # Tencent issue #31: the release's prepare command captures agent.patch
        # but omits the pre-injection copy required by three tasks' tests.
        capture = "git diff --staged > /logs/verifier/agent.patch 2>/dev/null || true"
        if self.snapshot_patch and capture in command:
            command = command.replace(capture, capture + "\ncp /logs/verifier/agent.patch /logs/verifier/pre_injected_agent.patch")
        return await self.environment.exec(command=command, **kwargs)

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
        metadata = getattr(getattr(self.task, 'config', None), 'metadata', {}) or {}
        packages = _VERIFIER_DEPENDENCIES.get(metadata.get('source_case'))
        if packages:
            setup = await self.environment.exec(
                "python -m pip install --disable-pip-version-check -q " + packages,
                cwd='/', user='root', timeout_sec=180)
            if setup.return_code != 0:
                raise RuntimeError('WorkBuddy verifier dependency setup failed')
        environment = self.environment
        self.environment = _Sync(environment, snapshot_patch=metadata.get('source_case') in _PATCH_SNAPSHOT_TASKS)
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
