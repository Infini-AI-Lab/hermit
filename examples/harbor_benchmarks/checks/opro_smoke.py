"""One real OPRO step with deterministic candidate & submissions, no API or login."""
import json
from pathlib import Path
import tempfile
import shutil
import sys

from hermit.agent.evolver.base import Workspace, Access, StepContext, Progress
from hermit.agent.evolver.methods.opro.evolver import OPROEvolver
from hermit.agent.model.direct import Reply
from hermit.config import Config
from hermit.spec import check_spec
from hermit.task.benchmark import Benchmark
from rollout import run

CANDIDATE = "Check all examples before submitting."


class FixedOptimizer:
    def configured(self, **kwargs):
        return self

    def run(self, messages):
        assert messages[0]["role"] == "user"
        return Reply(reply=f"<INS>{CANDIDATE}</INS>")


def smoke(bundle, base):
    cfg = Config.load(bundle / "run.yaml")
    data = Benchmark.from_config(cfg)
    train, val, test = [data.splits[k] for k in ("train", "val", "test")]
    if not (len(train) == len(val) == len(test) == 1 and train[0].startswith("mbpp-")):
        raise ValueError("use the three-row Google MBPP smoke bundle")
    ws = Workspace(*(base / k for k in ("adapter", "material", "task-info", "history", "state", "scratch", "output")))
    template = cfg.template_dir()
    shutil.copytree(template, ws.adapter)
    shutil.copytree(bundle / "task-info", ws.task_info)
    val_dir = base / "val"
    for path in (ws.history, ws.state, ws.scratch, ws.output, val_dir):
        path.mkdir()
    (val_dir / "tasks.jsonl").write_text(json.dumps(data.tasks[val[0]].given()) + "\n")

    def check(path):
        result = check_spec(Path(path), template, deploy=False)
        return {"passed": result.passed, "issues": [i.__dict__ for i in result.issues]}

    def score(task_ids, adapter):
        assert set(task_ids) <= set(train + val)
        # This controlled fixture forces opposite outputs for the two prompts.
        negative = (Path(adapter) / "ADAPTER.md").read_text().strip() != CANDIDATE
        return {"results": [run(bundle, k, negative, Path(adapter)) for k in task_ids]}

    ctx = StepContext(workspace=ws, access=Access(validation=val_dir),
                      params=cfg.data["evolver"]["params"], tools={"check_spec": check, "run_agent": score},
                      agent=FixedOptimizer(), progress=Progress(1, 1, True))
    engine = OPROEvolver()
    engine.setup(ctx)
    current = ws.learning_material / "current/tasks"
    current.mkdir(parents=True)
    (current / "seed.json").write_text(json.dumps(score(train, ws.adapter)["results"][0]))
    step = engine.step(ctx)
    assert step.status == "done" and step.extra["candidates"] == 2, step
    final = engine.finalize(ctx)
    state = json.loads((ws.state / "opro.json").read_text())
    assert state["final"] == 1 and [c["val"][val[0]] for c in state["candidates"]] == [0, 1], state
    assert (final.adapter / "ADAPTER.md").read_text().strip() == CANDIDATE
    run(bundle, test[0], adapter=final.adapter)
    print(final.summary)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        smoke(Path(sys.argv[1]).resolve(), Path(tmp))
