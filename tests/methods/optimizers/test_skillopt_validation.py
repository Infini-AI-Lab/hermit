"""SkillOpt's validation gate and cache, with scripted run_agent responses at the tool boundary.

Failed judges leave placeholder zeros in the real runner's records. They must not become candidate scores;
benchmark-scored actor failures and genuine zero scores still belong in the full validation denominator.
"""
import copy
import json
from types import SimpleNamespace

import pytest

from hermit.agent.evolver.methods.skillopt.evolver import SkillOptEvolver


@pytest.fixture
def gate(tmp_path):
    pytest.importorskip("skillopt")
    validation = tmp_path / "validation"
    validation.mkdir()
    (validation / "tasks.jsonl").write_text('{"id":"a"}\n{"id":"b"}\n')
    adapter = tmp_path / "adapter"
    adapter.mkdir()
    (adapter / "ADAPTER.md").write_text("Initial instructions\n")
    ctx = SimpleNamespace(params={}, access=SimpleNamespace(validation=validation),
                          workspace=SimpleNamespace(adapter=adapter, scratch=tmp_path / "scratch"), tools={})
    return SkillOptEvolver(), ctx, {"cache": {}}


def scored(task_id, score, **fields):
    return {"id": task_id, "status": "ok", "judge": {"score": score}, **fields}


@pytest.mark.parametrize("bad", [
    [], [scored("a", 1)], [scored("a", 1), scored("a", 1)],
    [scored("a", 1), scored("other", 1)],
    [scored("a", 1), scored("b", 0, status="judge_error",
                             outcome={"status": "infra", "failure_cause": "sandbox_failed"})],
    [scored("a", 1), scored("b", 0, status="error")],
    [scored("a", 1), scored("b", 0, outcome={"status": "infra"})],
    [scored("a", 1), scored("b", float("nan"))],
    [scored("a", 1), scored("b", float("inf"))],
    [scored("a", 1), {"id": "b", "status": "ok", "judge": {}}],
    [scored("a", 1), {"id": "b", "status": "ok", "judge": {"score": 0, "extra": {"f1": float("nan")}}}],
], ids=["empty", "missing", "duplicate", "unexpected", "judge-error", "actor-unscored", "infra",
        "nan", "infinity", "missing-score", "nan-soft"])
def test_an_invalid_validation_batch_is_not_cached_and_can_be_run_again(gate, bad):
    evolver, ctx, state = gate
    calls = []

    def run_agent(**kwargs):
        calls.append(kwargs)
        return {"results": copy.deepcopy(bad if len(calls) == 1 else [scored("b", 0), scored("a", 1)])}

    ctx.tools["run_agent"] = run_agent
    with pytest.raises(RuntimeError, match="validation"):
        evolver._validate(ctx, "Candidate instructions", state)
    assert state["cache"] == {}
    assert evolver._validate(ctx, "Candidate instructions", state) == (0.5, 0.5)
    assert evolver._validate(ctx, "Candidate instructions", state) == (0.5, 0.5)
    assert len(calls) == 2 and all(c["task_ids"] == ["a", "b"] for c in calls)


@pytest.mark.parametrize("outcome", [None, {"status": "timeout"}, {"status": "agent_error"}])
def test_a_scored_zero_stays_in_the_validation_denominator_and_is_cached(gate, outcome):
    evolver, ctx, state = gate
    calls = []

    def run_agent(**kwargs):
        calls.append(kwargs)
        return {"results": [scored("a", 1), scored("b", 0, outcome=outcome)]}

    ctx.tools["run_agent"] = run_agent
    assert evolver._validate(ctx, "Candidate instructions", state) == (0.5, 0.5)
    assert evolver._validate(ctx, "Candidate instructions", state) == (0.5, 0.5)
    assert len(calls) == 1


@pytest.mark.parametrize("tasks", [[], [{"id": "a"}, {"id": "a"}]])
def test_validation_requires_a_nonempty_set_of_distinct_tasks(gate, tasks):
    evolver, ctx, state = gate
    (ctx.access.validation / "tasks.jsonl").write_text("".join(json.dumps(t) + "\n" for t in tasks))
    ctx.tools["run_agent"] = lambda **_: {"results": [scored("a", 1)]}
    with pytest.raises(RuntimeError, match="validation"):
        evolver._validate(ctx, "Candidate instructions", state)
    assert state["cache"] == {}
