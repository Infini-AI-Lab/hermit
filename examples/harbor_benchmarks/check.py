"""Re-validate frozen bundles without starting a model, container or sandbox."""
import argparse
import hashlib
import json
from pathlib import Path

from hermit.agent.evolver.loader import find, instantiate
from hermit.trainer.trainer import needs_errors
from hermit.config import Config
from hermit.task.benchmark import Benchmark
from hermit.task.verify import environment
from hermit.common import load_callable

if __package__:
    from .bench import SPLITS, validate, grouped_split
else:
    from bench import SPLITS, validate, grouped_split


def check_training(state, splits):
    """Require the comparison requested by this example's one-step OPRO config."""
    candidates = state.get("candidates", [])
    if len(candidates) != 2 or not any(step.get("replies") for step in state.get("steps", [])):
        raise ValueError("OPRO did not score a new candidate. Check the optimizer call and skipped replies.")
    seed, proposal = (candidate.get("text") for candidate in candidates)
    if (not isinstance(seed, str) or not isinstance(proposal, str)
            or not proposal.strip() or proposal.strip() == seed.strip()):
        raise ValueError("OPRO needs a nonempty proposal distinct from the original prompt")
    if state.get("final") not in (0, 1):
        raise ValueError("OPRO selection is incomplete")
    for candidate in candidates:
        for split in ("train", "val"):
            if set(candidate.get(split, {})) != set(splits[split]):
                raise ValueError(f"incomplete OPRO {split} scores")


def check(folder, *, trained=False):
    folder = folder.resolve()
    manifest = json.loads((folder / "manifest.json").read_text())
    for name in ["run.yaml", *(f"splits/{k}.txt" for k in SPLITS)]:
        if manifest[name] != hashlib.sha256((folder / name).read_bytes()).hexdigest():
            raise ValueError(f"configuration or split has changed: {name}")
    cfg = Config.load(folder / "run.yaml")
    harbor = Path(cfg.data["environment"]["harbor"]["harbor"])
    counts = validate(folder, harbor)
    if counts != manifest["counts"]:
        raise ValueError("manifest counts do not match")
    judge = cfg.data["judge"]
    if load_callable(judge["path"] + ":" + judge["name"], cfg.base) is not environment:
        raise ValueError("expected the Harbor environment judge")
    data = Benchmark.from_config(cfg)
    if manifest["protocol"].startswith("research by"):
        groups = json.loads((folder / "groups.json").read_text())
        if data.splits != grouped_split(groups, manifest["name"]):
            raise ValueError("research groups have changed")
    evo = cfg.data["evolver"]
    # A partial export can have training rows without a separate validation
    # split. Keep those rows indexed but only evaluate the test split.
    expected = "opro" if data.splits["train"] and data.splits["val"] else "eval-only"
    if evo["name"] != expected or manifest["evolver"] != expected:
        raise ValueError("unexpected evolver for these splits")
    if expected != "eval-only":
        spec = find(evo["name"], cfg.base)
        method, _ = instantiate(spec, evo["params"])
        problems = needs_errors(cfg, spec.needs, method.supports_resume)
        if problems:
            raise ValueError(problems)
    if trained:
        if expected != "opro":
            raise ValueError("evaluation-only bundle has no OPRO comparison")
        trainer = cfg.data["trainer"]
        run = folder / trainer["output_dir"] / trainer["run_name"]
        state = json.loads((run / "workspace/state/opro.json").read_text())
        check_training(state, data.splits)
        print(f"OPRO compared two candidates and selected index {state['final']}")
    print(f"{folder.name}: {counts} {evo['name']} OK")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bundles", type=Path, nargs="+")
    p.add_argument("--trained", action="store_true", help="also check that one OPRO comparison completed")
    args = p.parse_args()
    for folder in args.bundles:
        check(folder, trained=args.trained)
