"""How much does ADR-012 tilt E1 vs E2? Reproduces the numbers quoted in docs/DECISIONS.md (ADR-012).

The str_replace closest-region hint was added after watching the 5 pilot episodes in results/effort-none, and those
tasks are also in the final 36. This prints the pilot tasks, how often the hint fired in each run, and the paired
E1-vs-E2 comparison with and without the pilot tasks.

    .venv/bin/python scripts/pilot_overlap.py
"""

import json
from pathlib import Path

from patchloop.evals.report import mcnemar_exact

RESULTS = Path(__file__).resolve().parents[1] / "results"
HINT = "most similar region of the file"


def resolved(run: str) -> dict[str, bool]:
    return {(e := json.loads(p.read_text()))["instance_id"]: e["grade"]["resolved"]
            for p in sorted((RESULTS / run / "episodes").glob("*__t1.json"))}


def hint_count(run: str) -> int:
    return sum(p.read_text().count(HINT) for p in (RESULTS / run / "trajectories").glob("*.jsonl"))


pilot = sorted(resolved("effort-none"))
e1, e2 = resolved("E1"), resolved("E2")
print("pilot tasks (development data):", ", ".join(pilot))
print(f"hint fired: E1 {hint_count('E1')} times, E2 {hint_count('E2')} times")
for label, tasks in (("all tasks", sorted(e1)), ("without pilot tasks", [t for t in sorted(e1) if t not in pilot])):
    only1 = sum(e1[t] and not e2[t] for t in tasks)
    only2 = sum(e2[t] and not e1[t] for t in tasks)
    print(f"{label}: n={len(tasks)}, only E1 {only1}, only E2 {only2}, exact McNemar p = {mcnemar_exact(only1, only2):.3f}")
