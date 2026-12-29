"""Parse per-test outcomes from `pytest -rA` short-summary lines."""

from __future__ import annotations

import re

_LINE = re.compile(r"^(PASSED|FAILED|ERROR|XFAIL|XPASS) (.+?)(?: - .*)?$")
RESULT_FLAGS = "-rA -q --tb=no --color=no -o console_output_style=classic"


def result_lines(output: str) -> list[tuple[str, str]]:
    """Every (outcome, nodeid) result line, in order and with repeats. SKIPPED lines carry no nodeid."""
    out = []
    for line in output.splitlines():
        m = _LINE.match(line.strip())
        if m and "::" in m.group(2):
            nodeid = m.group(2).strip()
            if m.group(1) == "ERROR" and nodeid.startswith("at "):
                continue
            out.append((m.group(1), nodeid))
    return out


def parse_outcomes(output: str) -> dict[str, str]:
    """nodeid -> PASSED | FAILED | ERROR | XFAIL | XPASS, first line wins. Text only: library code can print it."""
    out: dict[str, str] = {}
    for outcome, nodeid in result_lines(output):
        out.setdefault(nodeid, outcome)
    return out


def passed(outcomes: dict[str, str]) -> set[str]:
    return {k for k, v in outcomes.items() if v in ("PASSED", "XFAIL")}
