"""Task-level paired comparison of two runs with several trials (docs/EXPERIMENTS.md).

Trials are averaged within each task first, so a task counts once however many trials it has. The difference
is the mean over tasks of (rate in A - rate in B); its 95% interval comes from resampling tasks with
replacement. A sign test on the tasks where one arm did better is reported next to it.
"""

from __future__ import annotations

import random
from collections import defaultdict
from statistics import fmean

from .report import mcnemar_exact

# The five tasks watched while the str_replace hint was designed (ADR-012): development data, not held out.
DEV_TASKS = frozenset({"boltons____bool__-change_constant-016", "boltons____init__-swap_args-011",
                       "boltons____xor__-compare_flip-010", "boltons___get_apparent_index-compare_flip-001",
                       "boltons__backoff_iter-compare_flip-017"})


def per_task_rates(episodes: list[dict], exclude_infra: bool = True) -> dict[str, float]:
    """Mean resolved over trials, per task. Infrastructure errors (and quota stops) are not attempts."""
    by_task: dict[str, list[int]] = defaultdict(list)
    for e in episodes:
        if exclude_infra and (e["stop_reason"] == "error" or str(e["grade"].get("reason", "")).startswith("infra")):
            continue
        by_task[e["instance_id"]].append(int(e["grade"]["resolved"]))
    return {t: fmean(v) for t, v in by_task.items() if v}


def bootstrap_ci(diffs: list[float], n: int = 10_000, seed: int = 0) -> tuple[float, float]:
    rng = random.Random(seed)
    means = sorted(fmean(rng.choices(diffs, k=len(diffs))) for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def compare(a: list[dict], b: list[dict], exclude: frozenset[str] = frozenset()) -> dict:
    ra, rb = per_task_rates(a), per_task_rates(b)
    tasks = sorted((set(ra) & set(rb)) - exclude)
    if not tasks:
        raise ValueError("no task was attempted in both runs")
    diffs = [ra[t] - rb[t] for t in tasks]
    a_better, b_better = sum(d > 0 for d in diffs), sum(d < 0 for d in diffs)
    lo, hi = bootstrap_ci(diffs)
    return {"tasks": len(tasks), "rate_a": fmean(ra[t] for t in tasks), "rate_b": fmean(rb[t] for t in tasks),
            "diff": fmean(diffs), "ci95": [lo, hi], "a_better": a_better, "b_better": b_better,
            "sign_test_p": mcnemar_exact(a_better, b_better),
            "missing": sorted((set(ra) ^ set(rb)) - exclude)}


def compare_both_ways(a: list[dict], b: list[dict]) -> dict:
    """All tasks, and without the development tasks."""
    return {"all": compare(a, b), "held_out": compare(a, b, DEV_TASKS)}
