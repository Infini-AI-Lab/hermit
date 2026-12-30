"""SIGame Evolver stop and failure paths with a scripted developer and budget snapshot.

Check that unsubmitted edits stay out of the adapter, the game cap holds and a broken session stops the trial.
"""
from types import SimpleNamespace

import pytest

from hermit.agent.base.interface import Result
from hermit.agent.evolver.loader import find, instantiate


@pytest.mark.parametrize("step,reason,reply,expected", [
    (0, "output_token_budget", "SUBMIT", "output token budget exhausted"),
    (3, "output_token_budget", "SUBMIT", "output token budget exhausted"),
    (3, None, "FINISH", "developer finished"),
    (8, "submission_limit", "", "submission limit reached"),
])
def test_stopping_preserves_the_committed_policy_and_respects_the_game_limit(tmp_path, step, reason, reply, expected):
    ev, _ = instantiate(find("sigame"), {})
    policy = tmp_path / "policy"
    policy.mkdir()
    (policy / "policy.py").write_text("original")
    calls = []

    def status(n):
        assert n == step
        return {"remaining_rounds": 8 - step,
                "output_budget": {"stop_reason": reason if calls or n == 8 else None, "remaining": 10}}

    def develop(ctx, prompt, candidate, stream):
        calls.append(ctx.session)
        (candidate / "policy.py").write_text("unsubmitted edit")
        return Result(reply, session="developer", exit_code=0)

    ev.stream = SimpleNamespace(public=tmp_path, status=status)
    ev._develop = develop
    ws = SimpleNamespace(scratch=tmp_path / "scratch", adapter=tmp_path)
    ctx = SimpleNamespace(progress=SimpleNamespace(step=step), session="developer" if step else None, workspace=ws)
    result = ev.step(ctx) if step else ev.bootstrap(ctx)
    assert result.summary == expected
    assert result.status == ("done" if step == 8 else "stop")
    assert len(calls) == int(step < 8)
    assert (policy / "policy.py").read_text() == "original"


def test_a_lost_session_or_unknown_budget_closure_marks_the_trial_incomplete():
    ev, _ = instantiate(find("sigame"), {})
    ev.stream = SimpleNamespace(status=lambda n: {"remaining_rounds": 3, "output_budget": {"stop_reason": "down"}})
    for session in (None, "developer"):
        ctx = SimpleNamespace(progress=SimpleNamespace(step=5), session=session)
        result = ev.step(ctx)
        assert result.status == "stop" and result.extra["incomplete"]


@pytest.mark.parametrize("change,reason", [
    ({"enabled": False}, "enforced learner sandbox"),
    ({"enforce": "best_effort"}, "enforced learner sandbox"),
    ({"network": "host"}, "local budget proxy"),
    ({"allow": ["example.invalid"]}, "local budget proxy"),
    ({"forward": []}, "local budget proxy"),
    ({"forward": [8000, 8001]}, "local budget proxy"),
])
def test_unsafe_learner_settings_are_rejected_before_the_game_opens(change, reason):
    evolver, _ = instantiate(find("sigame"), {})
    settings = dict(enabled=True, enforce="required", network="isolated", forward=[8000], allow=[])
    with pytest.raises(ValueError, match=reason):
        evolver.setup(SimpleNamespace(sandbox=SimpleNamespace(**(settings | change))))
