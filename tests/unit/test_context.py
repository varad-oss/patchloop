from patchloop.agent import prompts
from patchloop.agent.context import ContextTracker, compact, last_observations
from patchloop.agent.loop import Budget, run_episode
from patchloop.agent.models import FakeModel, FatalModelError, RetryableModelError
from patchloop.agent.tools import Toolbox
from patchloop.agent.trajectory import Trajectory


def test_tracker_anchors_on_reported_usage():
    t = ContextTracker(soft_limit=1000)
    msgs = [{"role": "user", "content": "x"}, {"role": "assistant", "text": "", "tool_calls": [], "raw": None}]
    t.record(prompt_tokens=900, messages_len_after_reply=2)
    assert not t.should_compact("", msgs, [])
    msgs.append({"role": "tool", "results": [{"content": "y" * 2000}]})
    assert t.should_compact("", msgs, [])


def test_compaction_starts_fresh_list_and_keeps_old_untouched():
    old = [{"role": "user", "content": "TASK"},
           {"role": "assistant", "text": "", "tool_calls": [], "raw": None},
           {"role": "tool", "results": [{"tool_call_id": "1", "name": "bash", "content": "obs1", "is_error": False}]},
           {"role": "assistant", "text": "", "tool_calls": [], "raw": None},
           {"role": "tool", "results": [{"tool_call_id": "2", "name": "bash", "content": "obs2", "is_error": False},
                                        {"tool_call_id": "3", "name": "bash", "content": "obs3", "is_error": False}]}]
    snapshot = [dict(m) for m in old]
    model = FakeModel([{"text": "SUMMARY: edited foo.py"}])
    fresh, turn, attempts = compact(lambda request: (model.complete("SYS", request, []), 0), "TASK", old)
    assert attempts == 0
    assert old == snapshot
    assert len(fresh) == 1 and fresh[0]["role"] == "user"
    content = fresh[0]["content"]
    assert content.startswith("TASK") and "SUMMARY: edited foo.py" in content
    assert "obs2" in content and "obs3" in content and "obs1" not in content
    assert last_observations(old) == ["obs2", "obs3"]


def test_loop_compacts_when_over_soft_limit(mem_env):
    traj = Trajectory()
    big = "z" * 4000
    script = [{"calls": [("bash", {"command": f"echo {i} {big}"})]} for i in range(3)]
    script += [{"text": "summary of progress"}, {"calls": [("submit", {})]}]
    r = run_episode("bug", "pytest", FakeModel(script), Toolbox(mem_env, "pytest"),
                    Budget(max_steps=10, soft_prompt_tokens=2500), traj)
    assert r.compactions >= 1
    assert any(rec.get("event") == "compaction" for rec in traj.records)
    assert r.stop_reason == "submitted"


class FailsOnSummary:
    """A FakeModel whose compaction (summary) calls fail `failures` times with the given error first."""

    def __init__(self, script, failures, exc):
        self.inner, self.failures, self.exc, self.summary_calls = FakeModel(script), failures, exc, 0
        self.model = "fake"

    def complete(self, system, messages, tools):
        if messages[-1].get("content") == prompts.COMPACTION_REQUEST:
            self.summary_calls += 1
            if self.summary_calls <= self.failures:
                raise self.exc("429 rate limited")
        return self.inner.complete(system, messages, tools)


def _overflowing_script():
    big = "z" * 4000
    script = [{"calls": [("bash", {"command": f"echo {i} {big}"})]} for i in range(3)]
    return script + [{"text": "summary of progress"}, {"calls": [("submit", {})]}]


def test_rate_limit_during_compaction_is_retried(mem_env):
    model = FailsOnSummary(_overflowing_script(), failures=1, exc=RetryableModelError)
    traj = Trajectory()
    r = run_episode("bug", "pytest", model, Toolbox(mem_env, "pytest"),
                    Budget(max_steps=10, soft_prompt_tokens=2000), traj, sleep=lambda s: None)
    assert r.stop_reason == "submitted" and r.compactions >= 1
    assert r.retries == 1 and model.summary_calls == r.compactions + 1  # every reset succeeded; one was retried
    assert any(rec.get("event") == "retry" for rec in traj.records)


def test_permanent_failure_during_compaction_still_ends_cleanly(mem_env):
    model = FailsOnSummary(_overflowing_script(), failures=99, exc=RetryableModelError)
    r = run_episode("bug", "pytest", model, Toolbox(mem_env, "pytest"),
                    Budget(max_steps=10, soft_prompt_tokens=2000, max_retries=2), Trajectory(), sleep=lambda s: None)
    assert r.stop_reason == "error" and "compaction failed" in r.error and "gave up" in r.error
    assert model.summary_calls == 3  # 1 try + 2 retries


def test_fatal_error_during_compaction_is_not_retried(mem_env):
    model = FailsOnSummary(_overflowing_script(), failures=99, exc=FatalModelError)
    r = run_episode("bug", "pytest", model, Toolbox(mem_env, "pytest"),
                    Budget(max_steps=10, soft_prompt_tokens=2000), Trajectory(), sleep=lambda s: None)
    assert r.stop_reason == "error" and "compaction failed" in r.error and model.summary_calls == 1
