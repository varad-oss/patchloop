"""MCP server end-to-end with the SDK's own client, in-process, against toy_repo in Docker."""

import anyio
import pytest
from mcp import Client

from patchloop.mcp_server.server import build_server

pytestmark = pytest.mark.docker


def _text(result) -> str:
    return "".join(getattr(c, "text", "") for c in result.content)


# Read-only mount refusal: "Read-only file system" on Docker Desktop (macOS), "Permission denied" on Linux, where the
# host-owned files fail the sandbox user's permission check first (see test_sandbox_security.REFUSED).
REFUSED = ("Read-only file system", "Permission denied")


async def _assert_test_edit_refused(client) -> None:
    before = _text(await client.call_tool("bash", {"command": "sha256sum tests/test_stats.py"}))
    blocked = _text(await client.call_tool("bash", {"command": "echo x >> tests/test_stats.py"}))
    assert any(m in blocked for m in REFUSED), blocked
    assert _text(await client.call_tool("bash", {"command": "sha256sum tests/test_stats.py"})) == before


def test_mcp_client_fixes_toy_bug():
    server = build_server(idle_s=600)

    async def scenario():
        async with Client(server) as client:
            tools = {t.name for t in (await client.list_tools()).tools}
            assert {"bash", "view_file", "search", "str_replace", "run_tests", "diff"} <= tools
            before = _text(await client.call_tool("run_tests", {}))
            assert "1 failed" in before
            edit = _text(await client.call_tool("str_replace", {
                "path": "toyrepo/stats.py", "old_str": "(ordered[mid] + ordered[mid + 1])",
                "new_str": "(ordered[mid - 1] + ordered[mid])"}))
            assert edit.startswith("Edited")
            await _assert_test_edit_refused(client)
            after = _text(await client.call_tool("run_tests", {}))
            assert "6 passed" in after
            assert "ordered[mid - 1]" in _text(await client.call_tool("diff", {}))

    try:
        anyio.run(scenario)
    finally:
        server.session.shutdown()
    assert server.session.env is None


def test_mcp_on_your_own_repo(tmp_path, monkeypatch):
    """A copy of toy_repo stands in for a user's project: prepare it, fix it through MCP, host files untouched."""
    import shutil
    import subprocess
    from pathlib import Path

    from patchloop.mcp_server.prepare import prepare

    monkeypatch.setenv("PATCHLOOP_CACHE", str(tmp_path / "cache"))
    repo = tmp_path / "myproject"
    shutil.copytree(Path(__file__).parents[2] / "toy_repo", repo, ignore=shutil.ignore_patterns("__pycache__"))
    stats = repo / "toyrepo" / "stats.py"
    stats.write_text(stats.read_text().replace("(ordered[mid - 1] + ordered[mid])", "(ordered[mid] + ordered[mid + 1])"))
    (repo / ".env").write_text("API_KEY=do-not-copy-me\n")
    original = stats.read_text()

    cfg = prepare(repo, log=lambda *_: None)
    server = build_server(repo=repo, idle_s=600)

    async def scenario():
        async with Client(server) as client:
            assert "1 failed" in _text(await client.call_tool("run_tests", {}))
            assert "No such file" in _text(await client.call_tool("bash", {"command": "cat .env"}))
            await _assert_test_edit_refused(client)
            edit = _text(await client.call_tool("str_replace", {
                "path": "toyrepo/stats.py", "old_str": "(ordered[mid] + ordered[mid + 1])",
                "new_str": "(ordered[mid - 1] + ordered[mid])"}))
            assert edit.startswith("Edited")
            assert "6 passed" in _text(await client.call_tool("run_tests", {}))
            return _text(await client.call_tool("diff", {}))

    try:
        patch = anyio.run(scenario)
    finally:
        server.session.shutdown()
        subprocess.run(["docker", "image", "rm", "-f", cfg["image"]], capture_output=True, check=False)
    assert "+    return (ordered[mid - 1] + ordered[mid]) / 2" in patch
    assert stats.read_text() == original  # the agent edited a copy; the user's file is unchanged
    applied = subprocess.run(["git", "apply", "--check", "-"], input=patch.encode(), cwd=repo, capture_output=True)
    assert applied.returncode == 0, applied.stderr  # and the returned patch applies to the user's checkout


FIX = {"path": "toyrepo/stats.py", "old_str": "(ordered[mid] + ordered[mid + 1])", "new_str": "(ordered[mid - 1] + ordered[mid])"}


def test_edits_survive_the_idle_timeout(tmp_path, monkeypatch):
    """Short idle limit, real Docker: edit, wait until the sandbox is stopped, call again, the edit is still there."""
    import time

    monkeypatch.setenv("PATCHLOOP_CACHE", str(tmp_path))
    server = build_server(idle_s=1)

    async def scenario():
        async with Client(server) as client:
            assert _text(await client.call_tool("str_replace", FIX)).startswith("Edited")
            first = server.session.env.name
            for _ in range(40):
                if server.session.env is None:
                    break
                time.sleep(0.25)
            assert server.session.env is None, "the idle sandbox was not stopped"
            again = _text(await client.call_tool("run_tests", {}))
            assert "sandbox was restarted" in again and "restored" in again and "6 passed" in again
            assert server.session.env.name != first
            assert "ordered[mid - 1]" in _text(await client.call_tool("diff", {}))
            assert "discarded" in _text(await client.call_tool("reset", {}))
            assert "1 failed" in _text(await client.call_tool("run_tests", {}))

    try:
        anyio.run(scenario)
    finally:
        server.session.shutdown()


def test_edits_survive_killing_the_server(tmp_path):
    """The real stdio server is killed with SIGKILL after an edit; a new server process restores the edit."""
    import contextlib
    import os
    import signal
    import subprocess
    import sys

    from mcp.client.stdio import StdioServerParameters

    pidfile = tmp_path / "server.pid"
    env = {**os.environ, "PATCHLOOP_CACHE": str(tmp_path / "cache")}
    params = StdioServerParameters(command="bash", env=env, args=[
        "-c", f"echo $$ > {pidfile}; exec {sys.executable} -m patchloop.mcp_server.server"])
    before = set(subprocess.run(["docker", "ps", "-q"], capture_output=True, text=True).stdout.split())

    async def edit_then_kill():
        with contextlib.suppress(Exception):
            async with Client(params) as client:
                assert _text(await client.call_tool("str_replace", FIX)).startswith("Edited")
                os.kill(int(pidfile.read_text()), signal.SIGKILL)

    async def reconnect():
        async with Client(params) as client:
            reply = _text(await client.call_tool("run_tests", {}))
            assert "restored" in reply and "6 passed" in reply, reply
            assert "ordered[mid - 1]" in _text(await client.call_tool("diff", {}))

    try:
        anyio.run(edit_then_kill)
        anyio.run(reconnect)
    finally:  # SIGKILL skips the server's cleanup, so its container is left running
        left = set(subprocess.run(["docker", "ps", "-q"], capture_output=True, text=True).stdout.split()) - before
        if left:
            subprocess.run(["docker", "rm", "-f", *left], capture_output=True)
