"""cap-x scripts/skill_library_compilation/compile_skill_library.py at acac62f (capgym/cap-x, MIT; ../LICENSE):
EXCLUDED_FUNCTION_NAMES, SKILL_LIBRARY_PROMPT, FunctionInfo, AggregatedFunction, parse_functions_file,
filter_functions, format_functions_for_prompt, verbatim. Nothing else of the file is here; the imports are the ones
these need."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


EXCLUDED_FUNCTION_NAMES = {
    "main",
    "run",
    "execute",
    "test",
    "demo",
    "setup",
    "cleanup",
    "init",
    "initialize",
}


SKILL_LIBRARY_PROMPT = """You are an expert robotics software engineer curating a reusable skill library.

Below are function definitions extracted from successful robot manipulation code generations across multiple tasks and models.
These functions were composed by LLM coding agents to solve various manipulation tasks using a reduced/low-level robotics API.

Your task is to:
1. Identify the MOST USEFUL and REUSABLE functions that could form a general-purpose skill library
2. Group similar functions into categories (e.g., perception, motion, grasping, coordinate transforms)
3. For each category, select the BEST implementation(s) - prefer well-documented, general-purpose versions
4. Exclude task-specific or overly narrow functions
5. Note any functions that appear frequently - this indicates high utility

Output format:
- Organize by category
- For each selected function, explain WHY it's useful and reusable
- Include the full function code, along with proper Python docstring and type hints, return types, etc.
- Note how many times similar functions appeared (popularity)

Focus on functions that would be valuable additions to a robotics manipulation toolkit.

---
EXTRACTED FUNCTIONS (with occurrence counts and sources):
{functions}
"""


@dataclass
class FunctionInfo:
    """Information about a single function definition."""
    name: str
    signature: str
    full_code: str
    trials: list[int]
    model_name: str
    experiment_name: str
    
    @property
    def trial_count(self) -> int:
        return len(self.trials)


@dataclass 
class AggregatedFunction:
    """A function aggregated across multiple experiments."""
    name: str
    implementations: list[FunctionInfo]
    
    @property
    def total_occurrences(self) -> int:
        return sum(f.trial_count for f in self.implementations)
    
    @property
    def experiment_count(self) -> int:
        return len(self.implementations)
    
    @property
    def models(self) -> set[str]:
        return {f.model_name for f in self.implementations}
    
    def best_implementation(self) -> FunctionInfo:
        """Return the implementation with most occurrences (likely best tested)."""
        return max(self.implementations, key=lambda f: f.trial_count)


def parse_functions_file(file_path: Path, model_name: str, experiment_name: str) -> list[FunctionInfo]:
    """Parse a functions.txt file and extract function information."""
    functions = []
    
    try:
        content = file_path.read_text()
    except Exception:
        return functions
    
    # Split by function separator
    sections = content.split("────────────────────────────────────────────────────────────")
    
    for section in sections[1:]:  # Skip header
        section = section.strip()
        if not section:
            continue
        
        lines = section.split("\n")
        
        # Parse function name
        name_match = re.search(r"Function:\s*(\w+)", lines[0] if lines else "")
        if not name_match:
            continue
        name = name_match.group(1)
        
        # Skip excluded functions
        if name.lower() in EXCLUDED_FUNCTION_NAMES:
            continue
        
        # Parse trials
        trials = []
        trials_match = re.search(r"Found in trials:\s*([\d,\s]+)", section)
        if trials_match:
            trials = [int(t.strip()) for t in trials_match.group(1).split(",") if t.strip()]
        
        # Extract code (everything after the trials line)
        code_start = section.find("def ")
        if code_start == -1:
            continue
        
        full_code = section[code_start:].strip()
        
        # Extract signature (first line of def)
        sig_match = re.match(r"(def\s+\w+\s*\([^)]*\)[^:]*:)", full_code)
        signature = sig_match.group(1) if sig_match else f"def {name}(...)"
        
        functions.append(FunctionInfo(
            name=name,
            signature=signature,
            full_code=full_code,
            trials=trials,
            model_name=model_name,
            experiment_name=experiment_name,
        ))
    
    return functions


def filter_functions(
    functions: dict[str, AggregatedFunction],
    min_occurrences: int = 2,
) -> dict[str, AggregatedFunction]:
    """Filter functions based on criteria."""
    filtered = {}
    
    for name, func in functions.items():
        # Skip if too few occurrences
        if func.total_occurrences < min_occurrences:
            continue
        
        # Skip very short functions (likely trivial)
        best = func.best_implementation()
        if len(best.full_code.split("\n")) < 3:
            continue
        
        # Skip if name suggests task-specificity
        task_specific_patterns = [
            r"cube", r"stack", r"lift", r"wipe", r"spill", r"place_.*_on",
            r"pick_.*_up", r"grab_the", r"move_to_goal",
        ]
        if any(re.search(p, name.lower()) for p in task_specific_patterns):
            continue
        
        filtered[name] = func
    
    return filtered


def format_functions_for_prompt(functions: dict[str, AggregatedFunction]) -> str:
    """Format aggregated functions for the LLM prompt."""
    lines = []
    
    # Sort by total occurrences (most popular first)
    sorted_funcs = sorted(
        functions.values(),
        key=lambda f: f.total_occurrences,
        reverse=True
    )
    
    for func in sorted_funcs:
        best = func.best_implementation()
        models = ", ".join(sorted(func.models))
        
        lines.append(f"\n{'='*70}")
        lines.append(f"FUNCTION: {func.name}")
        lines.append(f"Total occurrences: {func.total_occurrences} (across {func.experiment_count} experiments)")
        lines.append(f"Models: {models}")
        lines.append(f"Best implementation from: {best.model_name}/{best.experiment_name} ({best.trial_count} trials)")
        lines.append("")
        lines.append(best.full_code)
    
    return "\n".join(lines)
