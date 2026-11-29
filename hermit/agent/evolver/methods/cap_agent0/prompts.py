"""The texts CaP-Agent0's acting loop and its skill-library synthesis send, from cap-x at acac62f (capgym/cap-x), each
with where it comes from. Two are adapted to the cap-harness engine and named so: the task prompt's last line (the
engine's programs may import only `math`) and ENGINE_RULES, a note after the synthesis prompt (a function the engine
would refuse cannot be in the library). Everything else is verbatim; tests/methods/cap_agent0 compares these with a
cap-x checkout when CAPX_ROOT names one.
"""
from __future__ import annotations

# --- the acting loop -------------------------------------------------------------------------------------------

# capx/envs/tasks/base.py CodeExecutionEnvBase.__init__: the system message of every code-generation request
SYSTEM_PROMPT = "You are a helpful assistant that generates Python code to directly solve the task."

# env_configs/libero/franka_libero_cap_agent0.yaml env.cfg.prompt, its last line adapted: upstream it reads "The
# functions (APIs) below are already imported to the environment. If you want to use numpy, you need to import it
# explicitly." (UPSTREAM_LAST_LINE); the engine's programs may import only `math` and are refused for the
# constructs ASPIRE cap_harness/runtime.py `_ProgramValidator` names.
UPSTREAM_LAST_LINE = ("The functions (APIs) below are already imported to the environment. If you want to use numpy, "
                      "you need to import it explicitly.\n")
ADAPTED_LAST_LINE = ("The functions (APIs) below are already imported to the environment. The only module you may "
                     "import is math (`import math`, without an alias): numpy and every other module are "
                     "unavailable, and code may not define classes, use `with`, `global`, `nonlocal`, `del` or "
                     "`async`, or use names or attributes that start with `_`.\n")
TASK_PROMPT = ("You are controlling a Franka Emika robot with API described below.\n"
               "Goal: {libero_environment_goal}\n"
               "You may write python code comments for reasoning but ONLY write the executable Python code and do "
               "not write it in code fences.\n"
               "After this code executes, you will be able to get a new observation of the environment and write "
               "new code to complete the task if needed.\n"
               + ADAPTED_LAST_LINE)

# env_configs/libero/franka_libero_cap_agent0.yaml env.cfg.multi_turn_prompt, verbatim
MULTI_TURN_PROMPT = ("The following code blocks were just executed:\n```python\n{executed_code}\n```\n"
                     "The current console stdout is:\n```\n{console_stdout}\n```\n"
                     "The current console stderr is:\n```\n{console_stderr}\n```\n"
                     "If there were no errors during compilation or execution, the console stderr will be empty. "
                     "If there were errors, consider regenerating the code.\n"
                     "Please respond with EXACTLY ONE of the following:\n"
                     "- The word 'REGENERATE' followed immediately by new Python code in a fenced code block "
                     "(```python...```) if you want to modify the code.\n"
                     "- The word 'FINISH' if the task appears to be complete\n")

# capx/envs/tasks/base.py CodeExecutionEnvBase._get_complete_prompt: the task prompt, then "APIs:", then each API's
# documentation after a blank line
APIS = "\nAPIs:\n"

# capx/envs/trial.py _capture_initial_visual_feedback: the initial scene's description, after the first user text
INITIAL_FEEDBACK = "The initial state of the environment is described as follows:\n{description}"

# capx/envs/trial.py _describe_initial_scene, verbatim
DESCRIBE_SYSTEM = ("You are a helpful assistant that describes the initial state of the "
                   "environment with the goal of the task in mind. You should try to provide "
                   "objective information and no assumptions. Do *NOT* write any code.")
DESCRIBE_USER = ("Describe the initial state of the environment with the goal of the "
                 "task in mind. You should try to provide objective information and no "
                 "assumptions. Do *NOT* write any code.")
MAIN_CAMERA = "Main camera view:"

# capx/envs/trial.py _get_visual_differencing_feedback, verbatim (the user text ends in two periods upstream)
DIFFERENCE_SYSTEM = ("You are a helpful assistant that describes the difference between the "
                     "current state of the environment and the previous state of the environment "
                     "with the goal of the task in mind and whether the task has been completed. "
                     "You should try to provide objective information and no assumptions. "
                     "Do *NOT* write any code.")
DIFFERENCE_USER = ("Describe the difference between the current state of the "
                   "environment and the previous state of the environment with the "
                   "goal of the task in mind and whether the task has been completed. "
                   "You should try to provide objective information and no assumptions. "
                   "Do *NOT* write any code..")
PREVIOUS_STATE = "Previous state (main camera):"
CURRENT_STATE = "Current state (main camera):"


def describe_messages(task_description: str, image_url: str) -> list[dict]:
    """capx/envs/trial.py _describe_initial_scene: the request (the main camera only: the paper's VDM)."""
    return [{"role": "system", "content": DESCRIBE_SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": task_description},
                                         {"type": "text", "text": DESCRIBE_USER},
                                         {"type": "text", "text": MAIN_CAMERA},
                                         {"type": "image_url", "image_url": {"url": image_url}}]}]


def difference_messages(task_description: str, previous_url: str, current_url: str) -> list[dict]:
    """capx/envs/trial.py _get_visual_differencing_feedback: the request for the two most recent frames."""
    return [{"role": "system", "content": DIFFERENCE_SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": task_description},
                                         {"type": "text", "text": DIFFERENCE_USER},
                                         {"type": "text", "text": PREVIOUS_STATE},
                                         {"type": "image_url", "image_url": {"url": previous_url}},
                                         {"type": "text", "text": CURRENT_STATE},
                                         {"type": "image_url", "image_url": {"url": current_url}}]}]


def synthesis_messages(successful: list[dict], prompt: list[dict], *, is_multiturn: bool,
                       single_model: bool) -> list[dict]:
    """capx/llm/client.py query_model_ensemble (single_model False) and query_single_model_ensemble (True): the
    synthesis request over the successful candidates ({model, temp, content}), its texts verbatim."""
    # Build synthesis prompt
    original_text = ""
    for msg in prompt:
        if msg["role"] == "user":
            c = msg["content"]
            if isinstance(c, list):
                original_text += "".join(x.get("text", "") for x in c if isinstance(x, dict))
            elif isinstance(c, str):
                original_text += c

    if single_model:
        candidates = "\n\n".join(
            f"--- Candidate (temp={r['temp']}) ---\n{r['content']}"
            for r in successful
        )
    else:
        candidates = "\n\n".join(
            f"--- Candidate ({r['model']}, temp={r['temp']}) ---\n{r['content']}"
            for r in successful
        )

    # Detect if this is a multiturn decision (candidates contain REGENERATE/FINISH)
    regenerate_count = sum(1 for r in successful
                           if isinstance(r.get("content"), str) and "REGENERATE" in r["content"])
    finish_count = sum(1 for r in successful if isinstance(r.get("content"), str) and "FINISH" in r["content"])

    if is_multiturn:
        synthesis_system_prompt = f"""You are synthesizing {len(successful)} candidate responses for a multi-turn robot control task.

    DECISION ANALYSIS:
    - {regenerate_count} candidates voted REGENERATE
    - {finish_count} candidates voted FINISH

    SYNTHESIS RULES:
    1. Analyze critically and assume no candidate is fully correct
    2. Prefer explicit checks over assumptions
    3. Combine the best ideas from multiple candidates when appropriate
    4. If candidates disagree fundamentally, choose the more robust approach
    5. Combine best code ideas from REGENERATE candidates

    OUTPUT FORMAT (strict):
    - You may include brief reasoning first
    - Then output "REGENERATE" on its own line followed by exactly ONE fenced code block, OR output "FINISH" on its own line
    """
    else:
        synthesis_system_prompt = f"""You are synthesizing {len(successful)} candidate Python solutions into one optimal program.

    SYNTHESIS RULES:
    1. Analyze critically and assume no candidate is fully correct
    2. Prefer explicit checks over assumptions
    3. Combine the best ideas from multiple candidates when appropriate
    4. If candidates disagree fundamentally, choose the more robust approach

    OUTPUT FORMAT (strict):
    You may include reasoning before the fenced code block.
    Output ONLY ONE fenced code block (```python...```) containing the complete final solution.
    Do NOT include any other code blocks or code snippets outside this single block.
    """

    synthesis_user_prompt = f"""Synthesize the best solution.

    <original_task_description>
    {original_text}
    </original_task_description>

    <candidate_solutions>
    {candidates}
    </candidate_solutions>
    """

    return [
        {
            "role": "system",
            "content": synthesis_system_prompt,
        },
        {
            "role": "user",
            "content": [
                {
                    "type": "text",
                    "text": synthesis_user_prompt,
                }
            ],
        },
    ]


# --- the skill-library synthesis -------------------------------------------------------------------------------

# Adapted (ours): after SKILL_LIBRARY_PROMPT (upstream/compile_skill_library.py, verbatim), the rules the library's
# functions run under: the engine prepends the library to every program, so a function it would refuse stops every
# program. The authors turned their curated text into the API module of nine functions themselves
# (capx/integrations/franka/libero_reduced_skill_library.py); the Evolver takes the functions from the reply's
# ```python blocks instead, so the note also asks for the code there.
ENGINE_RULES = """
---
The library is Python that runs under these rules, before every program the coding agent writes (ASPIRE's
Code-as-Policy harness): the only import is `import math` (no numpy, no other module); no classes, `with`, `global`,
`nonlocal`, `del`, `async` or decorators; no names or attributes that start with `_`; the only builtins are
{builtins}; besides them a function may use only `math`, the harness's functions and constructors ({api}), and the
library's other functions. Defaults are literals, and type hints name only builtins, the harness's constructors and
`math` (`list[float]`, `Pose`; any other, such as `List[float]` or `np.ndarray`, is removed). Each function needs a
docstring: the coding agent reads the library as each function's signature and docstring. Put the code of every
function you select in ```python blocks (top-level `def`s only); a function that breaks these rules is left out.
"""
