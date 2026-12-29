"""Task-level paired comparison: hand-made trials, and the committed E1/E2 runs (ADR-012's numbers)."""

import pytest

from patchloop.evals.paired import DEV_TASKS, compare, compare_both_ways, per_task_rates
from patchloop.evals.runner import load_episodes


def ep(task, trial, resolved, stop="submitted"):
    return {"instance_id": task, "trial": trial, "stop_reason": stop, "grade": {"resolved": resolved, "reason": "x"}}


def test_trials_are_averaged_within_a_task_and_errors_are_not_attempts():
    eps = [ep("t1", 1, True), ep("t1", 2, False), ep("t1", 3, True), ep("t2", 1, False, stop="error")]
    assert per_task_rates(eps) == {"t1": pytest.approx(2 / 3)}


def test_compare_pairs_tasks():
    a = [ep("t1", k, True) for k in (1, 2)] + [ep("t2", 1, True), ep("t2", 2, False)] + [ep("t3", 1, False)]
    b = [ep("t1", 1, False), ep("t2", 1, True), ep("t3", 1, False)]
    r = compare(a, b)
    assert r["tasks"] == 3 and r["diff"] == pytest.approx((1 - 0.5 + 0) / 3)
    assert (r["a_better"], r["b_better"]) == (1, 1)
    assert r["ci95"][0] <= r["diff"] <= r["ci95"][1]


def test_e1_e2_reproduce_adr_012():
    r = compare_both_ways(load_episodes("E1"), load_episodes("E2"))
    assert (r["all"]["tasks"], r["all"]["a_better"], r["all"]["b_better"]) == (36, 11, 2)
    assert round(r["all"]["sign_test_p"], 3) == 0.022
    assert (r["held_out"]["tasks"], r["held_out"]["a_better"], r["held_out"]["b_better"]) == (31, 9, 1)
    assert round(r["held_out"]["sign_test_p"], 3) == 0.021
    assert len(DEV_TASKS) == 5
