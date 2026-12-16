"""A finished session's formal batch, as RAX's launcher runs it once the exploring agent has exited
(services/agent_formal/checkpoint.py `after_exploration`, code mode): RAX's supervisor of the session, with its Gemini
router when the session has external perception, plays the submitted bundle on the session's formal layouts
(`run_submission`: each episode a fresh process in a fresh sandbox and environment, no agent, no retry). RAX's freeze of
the agent beforehand is for agent formal and adaptation, which this port does not run. Prints the batch's outcome.
Run with RAX's host Python from RAX's checkout (the judge does):

    $RAX_ROOT/runtime/envs/host/bin/python formal.py --root <session> [--key-file <openrouter key>]
"""
import argparse
import json
from pathlib import Path


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, required=True, help="the session's RAX directory")
    ap.add_argument("--key-file", type=Path, help="RAX's --key-file (the Gemini router's OpenRouter key)")
    args = ap.parse_args()
    from services.agent_formal.checkpoint import _outcome
    from services.controller.backend import make_backend
    from services.controller.frontend import load_configuration
    from services.controller.gemini import GeminiRouter, load_key
    from services.controller.storage import persist
    from services.controller.supervisor import Supervisor
    config = load_configuration(args.root / "configuration.json")
    key = load_key(args.key_file) if config.external_perception else None
    supervisor = Supervisor(config, lambda: make_backend(config), GeminiRouter(key) if key else None)
    try:
        submission = supervisor.state.get("submission")
        if not submission:
            outcome = {"status": "no_submission"}
        else:
            if not supervisor.submission_done():
                supervisor.run_submission()
            outcome = _outcome(supervisor.state.get("formal_batch"), supervisor.state, submission["bundle"])
        batch = supervisor.state.get("formal_batch") or {}
        outcome = {**(outcome or {"status": "no_result"}),
                   **{k: batch.get(k) for k in ("error_count", "unsuccessful_count", "interrupted_count",
                                               "infrastructure_error_count", "completed_episodes")
                      if k in batch},
                   "eval_seed": config.formal_collection, "first_layout": config.formal_seed,
                   "episodes": config.formal_episodes}
        persist(args.root / "hermit-formal.json", outcome)
    finally:
        supervisor.close()
    print(json.dumps(outcome))


if __name__ == "__main__":
    main()
