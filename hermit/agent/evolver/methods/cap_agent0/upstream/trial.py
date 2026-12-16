"""cap-x capx/envs/trial.py at acac62f (capgym/cap-x, MIT; ../LICENSE): _annotate_code_blocks, verbatim. Nothing else
of the file is here; the imports are the ones these need."""
from __future__ import annotations

from typing import Any


def _annotate_code_blocks(
    code_blocks: list[str],
    code_block_metadata: list[dict[str, Any]],
) -> str:
    """Join code blocks into a single string with ``# Code block N`` headers."""
    annotated = []
    for i, (block, metadata) in enumerate(zip(code_blocks, code_block_metadata, strict=False)):
        annotated.append(f"# Code block {i}\n{block}")
    return "\n\n".join(annotated)
