"""Restrict mutmut to the merge-decision functions in scripts/bootables.py."""
import ast
from functools import cache
from pathlib import Path

TARGET_FUNCTIONS = frozenset({
    "decide",
    "look_only",
    "text_flags",
    "impersonation_flags",
    "screenshot_flags",
})


@cache
def _target_line_ranges(filename: str) -> tuple[tuple[int, int], ...]:
    tree = ast.parse(Path(filename).read_text(encoding="utf-8"))
    return tuple(
        (node.lineno, node.end_lineno)
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name in TARGET_FUNCTIONS and node.end_lineno is not None
    )


def pre_mutation(context) -> None:
    line = context.mutation_id.line_number + 1  # mutmut line_number is 0-based
    ranges = _target_line_ranges(context.filename)
    if not any(start <= line <= end for start, end in ranges):
        context.skip = True
