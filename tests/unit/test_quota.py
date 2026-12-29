"""Free-tier limits: requests are spaced, the daily cap stops cleanly, and a quota stop is never a failed task."""

import pytest

from patchloop.agent.models import RetryableModelError
from patchloop.agent.quota import LimitedAdapter, QuotaExhausted, quota_day
from patchloop.evals import runner


class Inner:
    model = "m"

    def __init__(self, error=None):
        self.error, self.calls = error, 0

    def complete(self, system, messages, tools):
        self.calls += 1
        if self.error:
            raise self.error
        return "turn"


class Clock:
    def __init__(self, t=1_800_000_000.0):
        self.t, self.slept = t, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(round(s, 3))
        self.t += s


def limited(tmp_path, inner, rpm=0, rpd=0, clock=None):
    clock = clock or Clock()
    return LimitedAdapter(inner, rpm, rpd, tmp_path / "q.json", clock=clock, sleep=clock.sleep), clock


def test_requests_are_spaced_to_the_per_minute_limit(tmp_path):
    a, clock = limited(tmp_path, Inner(), rpm=12)
    for _ in range(3):
        a.complete("s", [], [])
    assert clock.slept == [5.0, 5.0]


def test_daily_cap_stops_before_sending_and_resets_at_midnight_pacific(tmp_path):
    inner = Inner()
    a, clock = limited(tmp_path, inner, rpd=2)
    a.complete("s", [], []), a.complete("s", [], [])
    with pytest.raises(QuotaExhausted):
        a.complete("s", [], [])
    assert inner.calls == 2
    day = quota_day(clock.t)
    while quota_day(clock.t) == day:
        clock.t += 3600
    assert a.complete("s", [], []) == "turn"


def test_daily_quota_error_becomes_quota_exhausted_but_minute_limits_stay_retryable(tmp_path):
    daily = RetryableModelError("429: quota GenerateRequestsPerDayPerProjectPerModel-FreeTier exceeded")
    with pytest.raises(QuotaExhausted):
        limited(tmp_path, Inner(daily))[0].complete("s", [], [])
    minute = RetryableModelError("429: quota GenerateRequestsPerMinutePerProjectPerModel-FreeTier exceeded")
    with pytest.raises(RetryableModelError):
        limited(tmp_path, Inner(minute))[0].complete("s", [], [])


def test_quota_stop_writes_no_episode_and_stops_the_run(tmp_path, monkeypatch):
    class Env:
        def __init__(self, *a):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            pass

        def tests_hash(self):
            return "h"

    class Broke:
        model = "m"

        def complete(self, *a):
            raise QuotaExhausted("daily quota used up")

    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(runner, "DockerEnv", Env)
    monkeypatch.setattr(runner, "model_for", lambda spec, task, effort: Broke())
    monkeypatch.setattr(runner, "Toolbox", lambda env, cmd, toolset: type("T", (), {
        "toolset": toolset, "specs": lambda self: []})())
    tasks = [{"instance_id": f"t{i}", "image": "i", "tests_dir": "tests", "bug_patch": "", "test_cmd": "pytest",
              "problem_statement": "p"} for i in range(3)]
    with pytest.raises(QuotaExhausted):
        runner.run_experiment("R", tasks, "gemini:m", concurrency=1, log=lambda *_: None)
    assert not list((tmp_path / "R").rglob("*__t1.json")) and not list((tmp_path / "R").rglob("*.jsonl"))
