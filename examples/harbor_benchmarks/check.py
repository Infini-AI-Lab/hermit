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
    from .checks.protocol import plan, report
    from .bench import SPLITS, validate
else:
    from checks.protocol import plan, report
    from bench import SPLITS, validate


def check_training(state, splits):
    """Require the comparison requested by this example's one-step OPRO config."""
    candidates = state.get("candidates", [])
    if len(candidates) != 2 or not any(step.get("replies") for step in state.get("steps", [])):
        raise ValueError("OPRO did not score a new candidate. Check the optimizer call and skipped replies.")
    seed, proposal = (candidate.get("text") for candidate in candidates)
    if (not isinstance(seed, str) or not isinstance(proposal, str)
            or not proposal.strip() or proposal.strip() == seed.strip()):
        raise ValueError("OPRO needs a nonempty proposal distinct from the original prompt")
    if type(state.get("final")) is not int or state["final"] not in (0, 1):
        raise ValueError("OPRO selection is incomplete")
    for candidate in candidates:
        for split in ("train", "val"):
            scores = candidate.get(split, {})
            if (not isinstance(scores, dict) or set(scores) != set(splits[split])
                    or any(type(x) not in (int, float) or not 0 <= x <= 1 for x in scores.values())):
                raise ValueError(f"incomplete OPRO {split} scores")

    def rank(i):
        # Match OPRO's validation selection, training tie break, then earliest candidate.
        val, train = (candidates[i][s] for s in ("val", "train"))
        return sum(val.values()) / len(val), sum(train.values()) / len(train), -i

    if state["final"] != max(range(2), key=rank):
        raise ValueError("OPRO selection disagrees with validation scores")


def trained_commit(tree, run_name, training, selected):
    """Eval records the trained commit before it updates the card and moves the final tag."""
    from hermit.adapter.manifest import CARD
    from hermit.tree import git

    commit = training.get("final_commit")
    if training.get("stop_reason") != "completed all epochs" or training.get("steps") != 1 or not commit:
        raise ValueError("expected one completed OPRO step and its final commit")
    if training.get("finalize", "").startswith("finalize failed"):
        raise ValueError("OPRO did not finish selecting an adapter")
    tagged = tree.resolve(run_name + "/final")
    if tagged != commit:
        parents = git(tree.repo, "show", "-s", "--format=%P", tagged)
        if parents != commit or tree.changed(commit, tagged) != [CARD]:
            raise ValueError("final tag differs from the trained adapter")
    if git(tree.repo, "show", f"{commit}:ADAPTER.md") != selected.strip():
        raise ValueError("trained adapter differs from the OPRO validation winner")
    return commit


def check(folder, *, trained=False, freeze=None, results=None):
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
    run = cfg.run_dir()
    if freeze or results:
        frozen = plan(folder, manifest, data.splits)
        if freeze:
            if run.exists():
                raise ValueError("freeze before training or evaluation in a fresh bundle")
            with freeze.open("x") as f:
                json.dump(frozen, f, indent=2)
                f.write("\n")
        elif json.loads(results.read_text()) != frozen:
            raise ValueError("bundle differs from the frozen plan")
    commit = None
    if trained or (results and expected == "opro"):
        from hermit.adapter.manifest import read_manifest
        from hermit.tree import Tree

        if expected != "opro":
            raise ValueError("evaluation-only bundle has no OPRO comparison")
        state = json.loads((run / "workspace/state/opro.json").read_text())
        check_training(state, data.splits)
        template = read_manifest(cfg.template_dir())["template"]
        training = json.loads((run / "summary.json").read_text())
        selected = state["candidates"][state["final"]]["text"]
        commit = trained_commit(Tree(cfg.tree_dir(template["id"])), cfg.run_name(), training, selected)
        if not results:
            print(f"OPRO compared two candidates and selected index {state['final']}")
    if results:
        summary = report(run, frozen, data.splits["test"], commit)
        summary["plan_sha256"] = hashlib.sha256(results.read_bytes()).hexdigest()
        print(json.dumps(summary, sort_keys=True))
        return
    print(f"{folder.name}: {counts} {evo['name']} OK")


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("bundles", type=Path, nargs="+")
    p.add_argument("--trained", action="store_true", help="also check that one OPRO comparison completed")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--freeze", type=Path, help="write a new study plan before any run")
    mode.add_argument("--report", type=Path, help="check a frozen plan and report complete test results")
    args = p.parse_args()
    if (args.freeze or args.report) and (len(args.bundles) != 1 or args.trained):
        p.error("use --freeze or --report with one bundle and without --trained")
    for folder in args.bundles:
        check(folder, trained=args.trained, freeze=args.freeze, results=args.report)
