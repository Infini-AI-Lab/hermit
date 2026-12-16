"""cap-x (https://github.com/capgym/cap-x, MIT, LICENSE here) at acac62fcb1b6f9e02975004a2c729a65e11bffed: the
pure-Python definitions CaP-Agent0's port calls, each copied verbatim as its source segment (the file's other
definitions are not here; each file's header names what it holds):

- trial.py          capx/envs/trial.py: `_annotate_code_blocks` (the trial's code as its summary holds it)
- client.py         capx/llm/client.py: `collapse_text_image_inputs`
- launch_utils.py   capx/utils/launch_utils.py: `_extract_code`, `_build_multi_turn_decision_prompt`,
                    `_parse_multi_turn_decision`
- parse_outputs.py  scripts/skill_library_compilation/parse_outputs.py: the function-definition regex and
                    `compile_successful_functions` (functions.txt of an experiment's successful trials)
- compile_skill_library.py  scripts/skill_library_compilation/compile_skill_library.py: `SKILL_LIBRARY_PROMPT`,
                    `EXCLUDED_FUNCTION_NAMES`, `FunctionInfo`, `AggregatedFunction`, `parse_functions_file`,
                    `filter_functions`, `format_functions_for_prompt`

The rest of cap-x's trial loop (capx/envs/trial.py `_run_single_trial`), its model client and its synthesis call
cannot be imported here: capx/envs and capx/integrations import torch, SAM 3, Ray, Open3D and JAX at package import,
capx/utils/launch_utils.py sets the process-wide multiprocessing start method when imported, and capx/llm/client.py
retries a failed request without end. ../actor.py and ../evolver.py reimplement those parts, naming for each the
upstream function it follows; tests/methods/cap_agent0 compares these copies, and the prompt texts in ../prompts.py,
with a cap-x checkout when CAPX_ROOT names one. The copies keep cap-x's annotations, which name types not imported here
(`np.ndarray`, `TrialData`): `from __future__ import annotations` leaves them unevaluated.
"""
UPSTREAM = "https://github.com/capgym/cap-x"
COMMIT = "acac62fcb1b6f9e02975004a2c729a65e11bffed"
