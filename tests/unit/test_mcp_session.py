"""The MCP session never loses edits silently: idle timeout, crash, server restart and reset, with a fake sandbox."""

import json
import threading
import time

import pytest

from patchloop.mcp_server import server as srv
from patchloop.sandbox.base import ExecResult

BASE = {"/workspace/pkg/mod.py": "def f(x):\n    return x + 1\n"}
TARGET = {"name": "proj", "image": "patchloop/user-proj:latest", "tests_dir": "tests", "test_cmd": "pytest tests",
          "bug_patch": None}
EDIT = {"path": "pkg/mod.py", "old_str": "x + 1", "new_str": "x + 2"}


class FakeEnv:
    """A sandbox that starts from BASE every time. diff() is JSON of changed files; `git apply` applies it."""

    starts = 0

    def __init__(self, image, tests_dir, bug_patch=None):
        self.files = dict(BASE)
        self.alive = True
        self.sleep_s = 0.0

    def start(self):
        FakeEnv.starts += 1
        return self

    def exec(self, command, timeout_s=60):
        if command.startswith("readlink -m -- "):
            return ExecResult(0, command.split("-- ", 1)[1].strip("'") + "\n")
        if command.startswith("git apply"):
            patch = json.loads(self.files[command.split()[-1]])
            if any(p not in self.files for p in patch):
                return ExecResult(1, "error: patch failed: pkg/gone.py")
            self.files.update(patch)
            return ExecResult(0, "")
        time.sleep(self.sleep_s)
        return ExecResult(0, f"ran: {command}")

    def write_file(self, path, content):
        self.files[path] = content
        return ExecResult(0, "")

    def read_file(self, path):
        return (self.files[path], "") if path in self.files else (None, "No such file")

    def diff(self):
        changed = {k: v for k, v in self.files.items() if k.startswith("/workspace/") and BASE.get(k) != v}
        return json.dumps(changed) if changed else ""

    def is_alive(self):
        return self.alive

    def close(self):
        self.alive = False


@pytest.fixture
def session(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHLOOP_CACHE", str(tmp_path))
    s = srv.SandboxSession(TARGET, idle_s=600, env_factory=FakeEnv)
    yield s
    s.shutdown()


def test_edit_survives_idle_timeout(session):
    assert session.call("str_replace", EDIT).startswith("Edited")
    session.close_env()  # what the idle reaper does
    reply = session.call("bash", {"command": "true"})
    assert "sandbox was restarted" in reply and "/tmp" in reply
    assert "x + 2" in session.diff()


def test_edit_survives_a_crashed_container(session):
    session.call("str_replace", EDIT)
    session.env.alive = False  # the container died
    assert "sandbox was restarted" in session.call("bash", {"command": "true"})
    assert "x + 2" in session.diff()


def test_edit_survives_a_server_restart(session, tmp_path):
    session.call("str_replace", EDIT)
    session.shutdown()
    again = srv.SandboxSession(TARGET, idle_s=600, env_factory=FakeEnv)
    try:
        assert "restored" in again.call("bash", {"command": "true"})
        assert "x + 2" in again.diff()
    finally:
        again.shutdown()


def test_patch_that_no_longer_applies_stops_instead_of_using_a_clean_copy(session):
    session.call("str_replace", EDIT)
    saved = session.patch_path
    saved.write_text(json.dumps({"/workspace/pkg/gone.py": "x"}))
    session.close_env()
    for _ in range(2):
        reply = session.call("view_file", {"path": "pkg/mod.py"})
        assert reply.startswith("ERROR") and str(saved) in reply and "reset" in reply
    assert session.env is None


def test_only_reset_discards_edits(session):
    session.call("str_replace", EDIT)
    assert "discarded" in session.reset()
    assert not session.patch_path.exists()
    session.close_env()
    assert "restored" not in session.call("bash", {"command": "true"})
    assert session.diff() == "(no changes)"


def test_saved_patches_are_private(session):
    session.call("str_replace", EDIT)
    assert session.patch_path.parent.stat().st_mode & 0o077 == 0
    assert session.patch_path.stat().st_mode & 0o077 == 0


def test_idle_timer_does_not_stop_a_running_command(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHLOOP_CACHE", str(tmp_path))
    s = srv.SandboxSession(TARGET, idle_s=0.05, env_factory=FakeEnv)
    try:
        s.call("view_file", {"path": "pkg/mod.py"})
        s.env.sleep_s = 0.5
        t = threading.Thread(target=s.call, args=("bash", {"command": "sleep"}))
        t.start()
        time.sleep(0.2)
        s.reap_if_idle()  # while the command runs
        assert s.env is not None and s.env.alive
        t.join()
    finally:
        s.shutdown()


def test_idle_sandbox_is_stopped_but_edits_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHLOOP_CACHE", str(tmp_path))
    s = srv.SandboxSession(TARGET, idle_s=0.01, env_factory=FakeEnv)
    try:
        s.call("str_replace", EDIT)
        time.sleep(0.05)
        s.reap_if_idle()
        assert s.env is None and s.patch_path.exists()
    finally:
        s.shutdown()
