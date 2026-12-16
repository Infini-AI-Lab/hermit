"""cap-x scripts/skill_library_compilation/parse_outputs.py at acac62f (capgym/cap-x, MIT; ../LICENSE):
FUNCTION_DEF_PATTERN, FUNCTION_SIG_PATTERN, extract_functions_from_code, compile_successful_functions, verbatim.
Nothing else of the file is here; the imports are the ones these need."""
from __future__ import annotations

import re
from typing import Dict


FUNCTION_DEF_PATTERN = re.compile(
    r'^(def\s+\w+\s*\([^)]*\)\s*(?:->\s*[^:]+)?:\s*\n(?:(?:[ \t]+.+\n?)+))',
    re.MULTILINE
)


FUNCTION_SIG_PATTERN = re.compile(
    r'^def\s+(\w+)\s*\(([^)]*)\)\s*(?:->\s*([^:]+))?:',
    re.MULTILINE
)


def extract_functions_from_code(code: str) -> list[dict]:
    """Extract all function definitions from code.
    
    Returns list of dicts with 'name', 'signature', and 'full_def' keys.
    """
    functions = []
    
    # Find all function definitions
    for match in FUNCTION_DEF_PATTERN.finditer(code):
        full_def = match.group(1).strip()
        
        # Extract signature info
        sig_match = FUNCTION_SIG_PATTERN.match(full_def)
        if sig_match:
            name = sig_match.group(1)
            params = sig_match.group(2).strip()
            return_type = sig_match.group(3).strip() if sig_match.group(3) else None
            
            signature = f"def {name}({params})"
            if return_type:
                signature += f" -> {return_type}"
            
            functions.append({
                'name': name,
                'signature': signature,
                'full_def': full_def,
            })
    
    return functions


def compile_successful_functions(sorted_results: Dict[int, TrialData]) -> str:
    """Extract and compile all function definitions from successful trials.
    
    Returns a formatted string listing all unique functions found.
    """
    all_functions = {}  # name -> list of (trial_idx, function_info)
    
    for trial_idx, trial_data in sorted_results.items():
        if not trial_data.task_completed:
            continue
        
        try:
            code = trial_data.summary_txt.read_text()
            functions = extract_functions_from_code(code)
            
            for func in functions:
                name = func['name']
                if name not in all_functions:
                    all_functions[name] = []
                all_functions[name].append((trial_idx, func))
        except Exception:
            continue
    
    if not all_functions:
        return "No function definitions found in successful trials."
    
    # Format output
    lines = [
        "Function Definitions from Successful Trials",
        "=" * 60,
        f"Total unique functions: {len(all_functions)}",
        "",
    ]
    
    for name in sorted(all_functions.keys()):
        occurrences = all_functions[name]
        trial_ids = [str(t[0]) for t in occurrences]
        
        lines.append(f"\n{'─' * 60}")
        lines.append(f"Function: {name}")
        lines.append(f"Found in trials: {', '.join(trial_ids)}")
        lines.append("")
        
        # Show the first occurrence's full definition
        _, func_info = occurrences[0]
        lines.append(func_info['full_def'])
    
    return "\n".join(lines)
