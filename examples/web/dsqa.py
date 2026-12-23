# -*- coding: utf-8 -*-
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Google DeepMind gbench b627a0c3, Apache-2.0 (see repository LICENSE).

Extracted the standalone grading and aggregation helpers from deepsearch_qa.py
and strip_thinking_tags from base.py. Omitted the gbench runner and model SDK.
"""
import json
import math
import re
import textwrap
from typing import Any, Dict, List, Optional, Tuple


def strip_thinking_tags(text: Optional[str]) -> str:
    """Strip <thought>...</thought> or <reasoning>...</reasoning> blocks if present."""
    if not text:
        return ""
    cleaned = re.sub(r"<thought>.*?</thought>", "", text, flags=re.DOTALL | re.IGNORECASE)
    cleaned = re.sub(r"<reasoning>.*?</reasoning>", "", cleaned, flags=re.DOTALL | re.IGNORECASE)
    # If output was entirely wrapped in thought tags, return stripped raw text
    return cleaned.strip() if cleaned.strip() else text.strip()


DEEPSEARCH_QA_PROMPT = textwrap.dedent("""\
Your task is to evaluate whether a given "AI Response" for a specific "User Prompt" arrived at the correct answer.

**Answer Correctness Task**

*   **Purpose:** Assess whether the AI response provides the correct answer(s) based on the provided "Correct Answer" and "Prompt Type".
*   **Process:**
    *   Identify the "Prompt Type": "<prompt_type>".
    *   Refer to the "Correct Answer": "<answer>".
    *   Based on the "Prompt Type", determine if the "AI Response" contains the expected answer(s).
        *   **'Single Answer'**: Check if the response provides the answer that addresses the user's question. It does not have to match the exact wording of the provided answer.
        *   **'Set Answer'**: Check if the response includes *each* item from the provided ground truth answers. The order might not matter unless specified otherwise. The response might include more answers than the list. Determine the correctness *only* based on the list first and then check if the response includes answers not in the list.
    *   **Explanation:** Provide a brief explanation justifying your assessment of answer correctness, referencing specific parts of the AI response and the correct answer.
    *   **Correctness Details:** Provide a dictionary, one key for each expected answer part, and value is a boolean indicating whether each expected answer part was found.
        *   For 'Set Answer', this will be a list of attributes, one for each item/part in the "Correct Answer". Each key will be a string indicating the expected answer part, and the value will be a boolean indicating whether that part was found in the response.
    *   **Excessive Answers:** Provide a list of strings, each indicating an excessive answer part. If the response provides answers that are **not** in the "Correct Answer" list, add these answers as excessive answers. Return an empty list when there's no excessive answers in the response.


**Output Format:**

Your evaluation *must* be structured as a nested JSON dictionary with the following top-level keys: `"Answer Correctness"`. Please return NULL if any of "Prompt", "AI Response" or "Correct Answer" is empty.
The value for `"Answer Correctness"` should be a dictionary containing `"Explanation"` (a string), `"Correctness Details"` (a dictionary where each key is the expected correct answer, and the value is a boolean indicating whether the response contains the correct answer), and `"Excessive Answers"` (a list of strings indicating the excessive answers).

Make sure you return a valid JSON string. Pay special attention to quotes, commas and special characters in the JSON string. Make sure to escape all special characters and quotes in the JSON string.


""")

GRADER_RATING_OUTPUT_EXAMPLE = r"""**Example (Partial):**

"```json
{{
  "Answer Correctness": {{
    "Explanation": "The response correctly identified Belgium and France but also includes an excessive answer, Italy.",
    "Correctness Details": {{
      "Belgium": true,
      "France": true,
    }},
    "Excessive Answers": [ "Italy" ]
  }}
}}
```"

**Now, proceed with the evaluation using the provided User Prompt, AI Response, and Correct Answer.**

User Prompt (Wrapped in <prompt> and </prompt>):
<prompt>
{prompt}
</prompt>
--------------------
**  Correct Answer (Wrapped in <answer> and </answer>):
Prompt Type: {prompt_type}
<answer>
{answer}
</answer>
--------------------
AI assistant response (Wrapped in <response> and </response>):
<response>
{response}
</response>

--------------------
Rating:"""


def grader_prompt(problem: str, answer_type: str, answer: str, response: str) -> str:
    """`_get_grader_model_input_for_row` from the starter notebook."""
    return DEEPSEARCH_QA_PROMPT + GRADER_RATING_OUTPUT_EXAMPLE.format(
        prompt=str(problem).strip(),
        prompt_type=str(answer_type).strip(),
        answer=str(answer).strip(),
        response=str(response).strip(),
    )


# ---- Rater-reply parsing: the notebook's helpers, same rules ----
def _parse_json_response(ori_json_response: str) -> Any:
    """JSON from the rater reply, unwrapping a ```json fence; None when unparseable."""
    try:
        json_str = ori_json_response.strip()
        start_marker = "```json"
        start_idx = json_str.find(start_marker)
        if start_idx != -1:
            json_str = json_str[start_idx + len(start_marker):].strip()
            end_idx = json_str.rfind("```")
            if end_idx != -1:
                json_str = json_str[:end_idx].strip()
        return json.loads(json_str)
    except json.JSONDecodeError:
        return None


def _get_answer_correctness_details(json_response: Any) -> Optional[Dict[str, bool]]:
    try:
        details = json_response["Answer Correctness"]["Correctness Details"]
        if isinstance(details, dict):
            if (all(isinstance(k, str) for k in details.keys())
                    and all(isinstance(v, bool) for v in details.values())):
                return details
        return None
    except (KeyError, TypeError):
        return None


def _get_excessive_answers(json_response: Any) -> Optional[List[str]]:
    """[] when the key is absent (valid), None when present but malformed."""
    try:
        excessive = json_response["Answer Correctness"]["Excessive Answers"]
        if isinstance(excessive, list) and all(isinstance(i, str) for i in excessive):
            return excessive
        return None
    except KeyError:
        return []
    except TypeError:
        return None


def parse_rating(text: str) -> Tuple[Optional[Dict[str, bool]], Optional[List[str]], Optional[str]]:
    """(correctness_details, excessive_answers, error) per `_reduce_llm_response_to_item_rating`."""
    if not text:
        return None, None, "Auto-rater response was empty."
    parsed = _parse_json_response(text)
    if not parsed:
        return None, None, "Invalid JSON response from auto-rater."
    node = parsed.get("Answer Correctness") if isinstance(parsed, dict) else None
    if not isinstance(node, dict):
        return None, None, "Missing or malformed 'Answer Correctness' node."
    if not isinstance(node.get("Explanation"), str):
        return None, None, "Missing or malformed 'Explanation' in Answer Correctness."
    details = _get_answer_correctness_details(parsed)
    if details is None:
        return None, None, "Invalid 'Correctness Details' in Answer Correctness."
    excessive = _get_excessive_answers(parsed)
    if excessive is None:
        return None, None, "Invalid 'Excessive Answers' in Answer Correctness."
    return details, excessive, None


def _calculate_metric(tp: int, fp: int, fn: int) -> Dict[str, float]:
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) > 0 else 0.0
    return {"precision": precision, "recall": recall, "f1_score": f1}


def score_item(details: Dict[str, bool], excessive: List[str]) -> Dict[str, Any]:
    """One rated item, exactly as the per-item body of the notebook's `aggregate_ratings`."""
    ratings = list(details.values())
    num_correct = sum(1 for r in ratings if r)
    has_expected = bool(ratings)
    all_expected_correct = has_expected and num_correct == len(ratings)
    has_excessive = bool(excessive)
    is_all_correct = (all_expected_correct or not has_expected) and not has_excessive
    fully_incorrect = has_expected and num_correct == 0
    correct_with_excessive = has_excessive and (all_expected_correct or not has_expected)
    if is_all_correct:
        category = "fully_correct"
    elif fully_incorrect:
        category = "fully_incorrect"
    elif correct_with_excessive:
        category = "correct_with_extraneous_answers"
    else:
        category = "partially_correct"
    out = {"is_all_correct": is_all_correct, "fully_incorrect": fully_incorrect,
           "correct_with_excessive": correct_with_excessive, "category": category,
           "expected_found": num_correct, "expected_total": len(ratings),
           "excessive_answers": list(excessive)}
    out.update(_calculate_metric(num_correct, len(excessive), len(ratings) - num_correct))
    return out


def _ci95(count: int, total: int) -> Optional[float]:
    """Half-width of the notebook's normal-approximation 95% interval, in percent."""
    if total <= 0:
        return None
    p = count / total
    return round(1.96 * math.sqrt(p * (1.0 - p) / total) * 100.0, 2)


def summarize(traces: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The notebook's project-level metrics over the rated traces (outages/invalid excluded)."""
    rated = [t for t in traces
             if t.get("judge_grade") != "JUDGE_OUTAGE" and not t.get("scoring_excluded")
             and isinstance(t.get("dsqa"), dict)]
    n = len(rated)
    out: Dict[str, Any] = {
        "num_rated": n,
        "num_empty_model_response": sum(1 for t in rated if t.get("dsqa_empty_response")),
        "num_invalid_auto_rater_response": sum(
            1 for t in traces if t.get("judge_grade") == "unparsed"),
        "num_judge_outage": sum(1 for t in traces if t.get("judge_grade") == "JUDGE_OUTAGE"),
        "num_harness_error": sum(1 for t in traces if t.get("harness_error")),
    }
    if not n:
        return out

    def pct(k: int, total: int) -> float:
        return round(100.0 * k / total, 2) if total else 0.0

    cats = [t["dsqa"].get("category") for t in rated]
    fc = cats.count("fully_correct")
    out.update({
        "fully_correct": pct(fc, n),
        "fully_correct_ci95": _ci95(fc, n),
        "fully_incorrect": pct(cats.count("fully_incorrect"), n),
        "correct_with_extraneous_answers": pct(cats.count("correct_with_extraneous_answers"), n),
        "partially_correct": pct(cats.count("partially_correct"), n),
        "precision": round(100.0 * sum(t["dsqa"]["precision"] for t in rated) / n, 2),
        "recall": round(100.0 * sum(t["dsqa"]["recall"] for t in rated) / n, 2),
        "f1_score": round(100.0 * sum(t["dsqa"]["f1_score"] for t in rated) / n, 2),
    })
    # The starter notebook's own aggregation drops empty model responses from every metric.
    kept = [t for t in rated if not t.get("dsqa_empty_response")]
    if kept:
        out["fully_correct_excluding_empty"] = pct(
            sum(1 for t in kept if t["dsqa"].get("category") == "fully_correct"), len(kept))
        out["f1_score_excluding_empty"] = round(
            100.0 * sum(t["dsqa"]["f1_score"] for t in kept) / len(kept), 2)
    by_type: Dict[str, List[bool]] = {}
    for t in rated:
        at = (t.get("extra_payload") or {}).get("answer_type") or "Unknown"
        by_type.setdefault(at, []).append(t["dsqa"].get("category") == "fully_correct")
    out["fully_correct_by_answer_type"] = {k: {"n": len(v), "fully_correct": pct(sum(v), len(v))}
                                           for k, v in sorted(by_type.items())}
    return out
