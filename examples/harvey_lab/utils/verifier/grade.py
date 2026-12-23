"""Private Harbor entry point. Only aggregate numbers may leave the verifier."""
from importlib.metadata import version
import json
import os
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch


def aggregate(result, dual):
    judges = list(result["per_judge"].values()) if dual else [result]
    count = judges[0]["n_criteria"]
    if (len(judges) != (2 if dual else 1) or count <= 0
            or any(j["n_grading_errors"] or j["n_criteria"] != count
                   or any(c["verdict"] not in {"pass", "fail"} for c in j["criteria_results"])
                   for j in judges)):
        raise ValueError("incomplete evaluation")
    rate = result["dual_criterion_pass"] if dual else result["n_passed"] / count
    reward = result["dual_all_pass_rate"] if dual else float(result["all_pass"])
    return {"reward": reward, "criterion_rate": rate, "criteria": count, "judges": len(judges)}


def evaluate(root, private, output, *, subscription_judge=None):
    os.environ["LAB_ROOT"] = str(root)
    if version("lab-core") != "1.4.0":
        raise RuntimeError("unexpected LAB version")

    task = root / "tasks/lab/matter"
    task.mkdir(parents=True)
    shutil.copyfile(private / "task.json", task / "task.json")
    run = root / "results/trial"
    run.mkdir(parents=True)
    if output.is_symlink() or not output.is_dir():
        raise ValueError("artifact directory unavailable")
    for path in output.rglob("*"):
        if path.is_symlink() or not (path.is_dir() or (path.is_file() and path.stat().st_nlink == 1)):
            raise ValueError("unsafe artifact")
    (run / "output").symlink_to(output, target_is_directory=True)
    from lab_core.evaluation import run_eval

    mode = (private / "mode").read_text().strip()
    from lab_core.evaluation import scoring

    # v1.4.0 swallows SDK exceptions in its matcher and returns {}. A valid
    # no-match response has every requested key with a null value instead.
    matcher = scoring._llm_match_deliverables

    def checked_match(unresolved, available_files, output_dir):
        result = matcher(unresolved, available_files, output_dir)
        if (not isinstance(result, dict) or set(result) != set(unresolved)
                or any(value is not None and value not in available_files for value in result.values())):
            raise ValueError("incomplete filename matching")
        return result

    with patch.object(scoring, "_llm_match_deliverables", checked_match):
        if subscription_judge is not None:
            if mode != "single":
                raise ValueError("subscription prototype requires single judge mode")
            return aggregate(run_eval.evaluate_run("trial", "lab/matter", subscription_judge, parallel=1), False)
        if mode == "dual":
            return aggregate(run_eval.evaluate_run_dual("trial", "lab/matter"), True)
        if mode != "single":
            raise ValueError("unknown judge mode")
        judge = run_eval.Judge(model=run_eval.JUDGE_MODELS[0])
        return aggregate(run_eval.evaluate_run("trial", "lab/matter", judge), False)


def publish(rewards, path):
    """Harbor reads this file from the host as its own user, before it takes ownership of root's files: the private
    umask must not cover it. It holds aggregates only."""
    path.write_text(json.dumps(rewards, allow_nan=False))
    path.chmod(0o644)


def main():
    # LAB writes per-criterion scores and prints filenames and exception messages.
    # Keep scores in a disposable private tree and silence even native subprocesses.
    os.umask(0o077)
    with open(os.devnull, "w") as sink:
        for fd in (1, 2):
            os.dup2(sink.fileno(), fd)
    try:
        with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
            rewards = evaluate(Path(tmp), Path("/tests"), Path("/workspace/output"))
    except Exception:
        # Hermit Harbor requires the named reward. Omitting it signals Unscored.
        rewards = {"judge_error": 1}
    publish(rewards, Path("/logs/verifier/reward.json"))


if __name__ == "__main__":
    main()
