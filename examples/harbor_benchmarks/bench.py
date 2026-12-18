"""Generate an atomic, versioned Harbor + Hermit bundle. No model invocation."""
import argparse
import hashlib
import importlib
import json
from pathlib import Path
import subprocess
import tempfile

import yaml
from hermit.config import Config
from hermit.harbor import dataset
from hermit.task.benchmark import Benchmark
from hermit.environment.harbor import HarborEnvironments
from hermit.agent.acting.agent import load_agent

if __package__:
    from .checks.protocol import PANEL, inventory, panel
    from .adapters.upstream.convert import HARBOR_REF
else:
    from checks.protocol import PANEL, inventory, panel
    from adapters.upstream.convert import HARBOR_REF

ROOT = Path(__file__).resolve().parent
LOCAL = ROOT / ".local"
UPSTREAM = {"swebench_multilingual": "repository", "livecodebench": "contest date", "osworld": "application domain"}
VISION = {"chartqa", "docvqa"}
CODEX_VERSION = "0.177.3"
INFO = {
    "swebench_multilingual": "Repair a repository in /testbed. Resolve the issue without breaking existing tests.",
    "mbpp": "Write the requested Python solution in /app/solution.py. The verifier runs the task tests.",
    "livecodebench": "Write /app/solution.py for standard I/O or the specified Python interface. All cases must pass.",
    "chartqa": "Read the provided chart. Give only the answer. Score is relaxed chart accuracy.",
    "docvqa": "Extract a short answer from the document. Score is average normalized Levenshtein similarity.",
    "alfworld": "Interact with the text environment using alf. Complete the household goal within the action budget.",
    "metaworld": "Write /app/policy.py to control the manipulator. Score is success averaged over held-out seeds.",
    "osworld": "Use desktop to operate the Ubuntu guest. The verifier checks the final application state.",
}
SPLITS = ("train", "val", "test")


def grouped_split(groups, name):
    """Research only. Never split one repo/day/application across sets."""
    units = sorted(set(groups.values()))
    if len(units) < 3:
        raise ValueError(f"research mode needs >=3 distinct groups by {UPSTREAM[name]}")
    if name != "livecodebench":
        units.sort(key=lambda x: hashlib.sha256(x.encode()).digest())
    n = len(units)
    i = max(1, min(n - 2, int(.7 * n)))
    j = max(i + 1, min(n - 1, int(.8 * n)))
    assignment = {k: ("train" if m < i else "val" if m < j else "test") for m, k in enumerate(units)}
    return {s: [k for k, g in groups.items() if assignment[g] == s] for s in SPLITS}


def use_qemu_forwarding(task):
    """Keep the upstream guest IP, but use QEMU's forwarded ports in the container."""
    env = task / "environment"
    compose = env / "docker-compose.yaml"
    spec = yaml.safe_load(compose.read_text())
    main = spec["services"]["main"]
    settings = main["environment"]
    guest = settings["VM_NET_IP"]
    if guest != "172.30.0.2" or settings["USER_PORTS"] != "5000,8080,9222":
        raise ValueError("unexpected upstream OSWorld network layout")
    settings.update(NETWORK="user", VM_NET_IP="127.0.0.1")
    main["entrypoint"] = ["/usr/bin/tini", "-s", "/usr/bin/env", f"VM_NET_IP={guest}",
                          "/usr/local/bin/osworld-entrypoint.sh"]
    main["healthcheck"]["test"] = ["CMD-SHELL", "curl --max-time 4 -fsS -X POST "
                                   "http://127.0.0.1:5000/screen_size >/dev/null"]
    compose.write_text(yaml.safe_dump(spec, sort_keys=False))
    # CLI subprocesses can discard VM_NET_IP. Set the same fallback for both
    # the desktop bridge and the verifier, without altering the task or reward.
    for path in (env / "desktop/osworld/session.py", task / "tests/osworld/session.py",
                 task / "tests/verifier.py", task / "tests/test.sh"):
        text = path.read_text()
        if text.count(guest) != 1 or "VM_NET_IP" not in text:
            raise ValueError(f"unexpected VM address in {path.name}")
        path.write_text(text.replace(guest, "127.0.0.1"))


def generate(args, work, population):
    name = args.name
    dest = work / "tasks"
    dest.mkdir()
    if name not in UPSTREAM:
        adapter = importlib.import_module((".adapters." if __package__ else "adapters.") + name, package=__package__)
        if name == "docvqa":
            return adapter.prepare(args.source, dest, args.limit, population=population)
        return adapter.prepare(args.source, dest, args.limit)
    version = subprocess.check_output(["git", "-C", args.upstream, "rev-parse", "HEAD"], text=True).strip()
    if version != HARBOR_REF:
        raise ValueError("use the pinned Harbor checkout from setup.sh")
    cmd = [args.converter, ROOT / "adapters/upstream/convert.py", name,
           args.upstream.resolve(), args.source, dest]
    if args.limit:
        cmd.extend(["--limit", str(args.limit)])
    subprocess.run(cmd, check=True)
    groups = json.loads((work / "groups.json").read_text())
    if name == "osworld" and args.osworld_network == "user":
        for key in groups:
            use_qemu_forwarding(dest / key)
    if args.research:
        return grouped_split(groups, name)
    return {"train": [], "val": [], "test": list(groups)}


def run_config(name, splits, args, folder):
    data = {"tasks": "tasks.jsonl", **{s: f"splits/{s}.txt" for s in SPLITS},
            "step_size": max(1, len(splits["train"])), "shuffle_seed": 42}
    agent = {"base": "codex", "concurrency": 1,
             "model": {"name": args.model, "login": "chatgpt", "effort": "medium"},
             "codex": {"web_search": False, "version": CODEX_VERSION}}
    if name in VISION and args.vision_agent == "answer":
        agent = {"name": "answer", "concurrency": 1, "params": {
            "model": args.vision_model, "instruction_file": "/app/question.txt",
            "attachments": ["/app/image.png"], "answer_file": "/app/answer.txt", "max_tokens": 1024}}
    elif name in VISION:
        agent["codex"]["args"] = ["--image=/app/image.png"]
    config = {
        "data": data, "task_info": "task-info", "agent": agent,
        "environment": {"harbor": {"benchmark": "benchmark.yaml",
                                   "harbor": str(args.harbor.absolute()),
                                   "jobs_dir": str(folder / "jobs")}},
        "judge": {"path": "hermit.task.verify", "name": "environment"},
        "template": "prompt-only@1.0", "evolver": {"name": "eval-only"},
        "trainer": {"run_name": name.replace("_", "-"), "output_dir": "runs",
                    "epochs": 1, "budget": {"hours": 24}, "call_timeout_min": 720},
        "eval": {"repeats": 1},
    }
    if args.codex_release is not None:
        release = args.codex_release.resolve(strict=True)
        binary = release / "bin/codex"
        manifest = release / "codex-package.json"
        if ("codex" not in agent or not manifest.is_file()
                or not binary.is_file() or binary.resolve() != binary or not binary.stat().st_mode & 0o111):
            raise ValueError(f"expected a standalone Codex {CODEX_VERSION} release with an executable bin/codex")
        package = json.loads(manifest.read_text())
        if (package.get("version") != CODEX_VERSION or package.get("entrypoint") != "bin/codex"
                or "-linux-" not in package.get("target", "")):
            raise ValueError(f"expected the Linux Codex {CODEX_VERSION} package")
        if any(p.name not in {"bin", "codex-package.json", "codex-path", "codex-resources"}
               for p in release.iterdir()) or any(release.rglob("auth.json")):
            raise ValueError("mount only a clean standalone release, never a Codex home directory")
        target = "/opt/hermit-codex"
        agent["codex"]["bin"] = target + "/bin/codex"
        config["environment"]["harbor"]["environment"] = {"mounts": [
            {"type": "bind", "source": str(release), "target": target, "read_only": True}]}
    if splits["train"] and splits["val"]:
        config["evolver"] = {"name": "opro", "params": {
            "question_field": "instruction", "n_candidates": 1, "select": "validation",
            "num_exemplars": min(3, len(splits["train"])), "top_k": 2,
            "temperature": None}}  # Codex sessions do not expose sampling temperature.
        config["llm"] = {"cli": "codex", "model": args.model, "login": "chatgpt",
                         "effort": "medium", "web_search": False, "isolation": "sandbox", "timeout": 3600}
    return config


def validate(folder, harbor, *, locked=True):
    """Load real Harbor Task objects and Hermit's real config, actor and dataset."""
    root = folder / "tasks"
    if locked:
        errors = dataset.check_lock(root, folder / "dataset.lock")
        if errors:
            raise ValueError(errors[:5])
    subprocess.run([harbor.parent / "python", ROOT / "validate_tasks.py", root], check=True)
    config = Config.load(folder / "run.yaml")
    bench = Benchmark.from_config(config)
    if bench.overlaps() or not bench.tasks:
        raise ValueError(bench.overlaps() or "empty benchmark")
    source = json.loads((folder / "dataset.lock").read_text())["source"]
    pool = inventory(folder, source, bench.splits)
    if source["protocol"].startswith("research by"):
        groups = json.loads((folder / "groups.json").read_text())
        if pool != grouped_split(groups, source["name"]):
            raise ValueError("research groups have changed")
    ids = sum(pool.values(), [])
    if not bench.splits["test"] or len(ids) != len(set(ids)) or set(ids) != set(bench.tasks):
        raise ValueError("need a test split, and exactly one assignment for each task")
    actor = config.data["agent"]
    load_agent(actor["name"], actor.get("params"), config.base)
    envs = HarborEnvironments(config.data["environment"]["harbor"], base=config.base)
    if envs.tasks_dir != root.resolve():
        raise ValueError("Harbor points to the wrong task directory")
    rows = dataset.index(root)
    if rows != [t.given() for t in bench.tasks.values()]:
        raise ValueError("Hermit task index does not match the Harbor tasks")
    return {s: len(v) for s, v in bench.splits.items()}


def build(args):
    folder = args.out.resolve()
    folder.parent.mkdir(parents=True, exist_ok=True)
    if folder.exists():
        raise FileExistsError(f"refusing to replace {folder}; select a new --out")
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        work = Path(tmp) / "bundle"
        work.mkdir()
        population = {}
        splits = generate(args, work, population)
        tasks = work / "tasks"
        rows = dataset.index(tasks)
        if not rows:
            raise ValueError("no tasks emitted")
        if not splits["test"]:
            raise ValueError("no test rows: increase --limit or provide a source with a held-out split")
        (work / "tasks.jsonl").write_text("".join(dataset.jsonl_line(row).rstrip("\n") + "\n" for row in rows))
        (work / "splits").mkdir()
        sampled = args.limit is None and not args.full and args.name != "metaworld"
        if sampled:
            for key in SPLITS:
                (work / f"splits/full_{key}.txt").write_text("".join(k + "\n" for k in splits[key]))
            groups = json.loads((work / "groups.json").read_text()) if args.name in UPSTREAM else None
            splits = panel(args.name, splits, groups)
        for key in SPLITS:
            (work / "splits" / f"{key}.txt").write_text("".join(k + "\n" for k in splits[key]))
        (work / "task-info").mkdir()
        (work / "task-info/README.md").write_text(
            "# " + args.name + "\n\n" + INFO[args.name] +
            "\nUse only the supplied observations and tools. Do not inspect the verifier or reference files.\n")
        meta = {"name": args.name, "limit": args.limit, "converter": HARBOR_REF if args.name in UPSTREAM else "local",
                "protocol": ("research by " + UPSTREAM[args.name] if args.research else
                             "evaluation only" if args.name in UPSTREAM else "adapter split")}
        if sampled:
            meta["sampling"] = PANEL
        if population:
            meta["population"] = population
        if args.name == "osworld":
            meta["osworld_network"] = args.osworld_network
        (work / "dataset.lock").write_text(json.dumps(dataset.lock_of(tasks, source=meta), indent=2))
        (work / "benchmark.yaml").write_text(yaml.safe_dump({"tasks_dir": "tasks", "docker_cleanup": "images_keep"}))
        cfg = run_config(args.name, splits, args, folder)
        (work / "run.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
        counts = validate(work, args.harbor)
        for key in [*SPLITS, "config"]:
            path = "run.yaml" if key == "config" else f"splits/{key}.txt"
            meta[path] = hashlib.sha256((work / path).read_bytes()).hexdigest()
        meta["counts"] = counts
        meta["evolver"] = cfg["evolver"]["name"]
        (work / "manifest.json").write_text(json.dumps(meta, indent=2) + "\n")
        work.rename(folder)
    return meta


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("name", choices=INFO)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--out", type=Path)
    size = parser.add_mutually_exclusive_group()
    size.add_argument("--full", action="store_true", help="use every eligible task instead of the 50/24/100 panel")
    size.add_argument("--limit", type=int, help="cap total number of tasks, e.g. 3 for smoke")
    parser.add_argument("--research", action="store_true", help="split upstream test-only tasks for research")
    parser.add_argument("--upstream", type=Path, default=LOCAL / "harbor")
    parser.add_argument("--converter", type=Path, default=LOCAL / "upstream/bin/python")
    parser.add_argument("--harbor", type=Path, default=LOCAL / "venv/bin/harbor")
    parser.add_argument("--model", default="gpt-5.6-luna")
    parser.add_argument("--vision-agent", choices=("answer", "codex"), default="answer")
    parser.add_argument("--vision-model", help="AnswerAgent model (default: openai/gpt-4.1)")
    parser.add_argument("--codex-release", type=Path, help="trusted standalone Linux release directory to mount read-only")
    parser.add_argument("--osworld-network", choices=("upstream", "user"), default="upstream")
    args = parser.parse_args()
    args.out = args.out or ROOT / "build" / args.name
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be positive")
    if args.research and args.name not in UPSTREAM:
        parser.error("this adapter already defines its own splits")
    if args.osworld_network == "user" and args.name != "osworld":
        parser.error("--osworld-network user requires osworld")
    if args.vision_agent == "codex" and args.name not in VISION:
        parser.error("--vision-agent codex requires chartqa or docvqa")
    if args.vision_model and (args.name not in VISION or args.vision_agent != "answer"):
        parser.error("--vision-model requires the image AnswerAgent; Codex uses --model")
    if args.codex_release and args.name in VISION and args.vision_agent != "codex":
        parser.error("--codex-release requires --vision-agent codex for image tasks")
    args.vision_model = args.vision_model or "openai/gpt-4.1"
    print(json.dumps(build(args), indent=2))


if __name__ == "__main__":
    main()
