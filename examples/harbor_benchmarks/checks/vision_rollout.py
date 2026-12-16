"""Hermit + Docker smoke, substituting only the model call with a checked oracle.

LITELLM_LOCAL_MODEL_COST_MAP=True .local/hermit-env/bin/python checks/vision_rollout.py build/chartqa build/docvqa
"""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
from unittest.mock import patch

from hermit.agent.acting.agent import load_agent
from hermit.agent.model.direct import Direct, Reply
from hermit.config import Config
from hermit.environment.harbor import HarborEnvironments
from hermit.task.benchmark import Benchmark
from hermit.task.verify import environment
from hermit.trainer.rollout import run_one
from verdict import require_score


def check(folder: Path, negative: bool = False) -> None:
    config = Config.load(folder.resolve() / "run.yaml")
    spec = config.data["agent"]
    if spec["name"] != "answer":
        raise ValueError(f"{folder} is not an AnswerAgent bundle")
    settings = dict(config.data["environment"]["harbor"], infra_retries=0, disk_gate_wait_s=10)
    envs = HarborEnvironments(settings, base=config.base)
    task = Benchmark.from_config(config).split("test")[0]
    root = envs.task_dir(task)
    ref = json.loads((root / "tests/gold.json").read_text())["answers"][0]
    question = (root / "environment/question.txt").read_text().strip()
    image = (root / "environment/image.png").read_bytes()
    adapter = config.template_dir()
    context = (adapter / "ADAPTER.md").read_text().strip()

    def respond(messages):
        if messages[0]["role"] != "system" or messages[0]["content"].strip() != context:
            raise AssertionError("prompt-only adapter missing from system message")
        text, attachment = messages[-1]["content"]
        if text["text"] != question:
            raise AssertionError("question changed on the way to the model")
        media, raw = attachment["image_url"]["url"].split(",", 1)
        if media != "data:image/png;base64" or base64.b64decode(raw, validate=True) != image:
            raise AssertionError("image did not reach the model intact")
        return Reply(reply="__incorrect_answer_for_smoke_test__" if negative else ref)

    # Disable the configured provider entirely, including credential handling.
    model = {"model": "offline", "base_url": "http://127.0.0.1:1/v1"}
    agent = load_agent(spec["name"], dict(spec["params"], model=model), config.base)
    with patch.object(Direct, "run", side_effect=respond) as model_call:
        result = run_one(task, adapter, agent.run, environment, envs)
    evidence = {"id": task.id, "status": result["status"], "score": result["judge"]["score"],
                "control": "negative" if negative else "positive",
                "deterministic_calls": model_call.call_count, "log": result.get("log")}
    print(json.dumps(evidence), flush=True)
    require_score(result, int(not negative))
    if model_call.call_count != 1:
        raise AssertionError(result.get("error") or result["judge"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folders", type=Path, nargs="+")
    parser.add_argument("--negative", action="store_true")
    args = parser.parse_args()
    for folder in args.folders:
        check(folder, args.negative)
