"""PatchLoop's tools over MCP (official Python SDK v2, `mcp.server.mcpserver.MCPServer`).

One sandbox container per MCP session (a stdio server process serves one session). It is created
lazily on the first tool call, stopped after PATCHLOOP_MCP_IDLE_S seconds without a call (never during
one), and on shutdown. Edits are never lost silently: the patch is saved on the host after every call that
can change files and restored in the next sandbox; only the reset tool discards it. Same isolation as
episodes: no network, read-only tests, non-root, no capabilities.

The tool descriptions are the same plain descriptions the agent gets; they contain no hidden
instructions. The target is either your own repository or a benchmark task:
  --repo PATH / PATCHLOOP_MCP_REPO   a repository prepared with `patchloop mcp-prepare PATH`. The agent edits a
                                     copy inside the sandbox; `diff` returns the patch for you to review and apply.
  PATCHLOOP_MCP_TASK                 a task JSON (default, the demo: bench/toy/toy__median-even.json)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
from contextlib import asynccontextmanager
from pathlib import Path

import anyio
from mcp.server.mcpserver import MCPServer

from ..agent.models import ToolCall
from ..agent.tools import TOOL_SPECS, Toolbox
from ..config import ROOT
from ..sandbox.base import SandboxError
from ..sandbox.docker_env import DockerEnv, cache_root
from .prepare import PrepareError, load_config, repo_changed, repo_key

DEFAULT_TASK = ROOT / "bench" / "toy" / "toy__median-even.json"


CHANGING_TOOLS = {"bash", "str_replace", "run_tests"}  # calls after which the patch is saved on the host
RESTORE_PATH = "/tmp/patchloop_restore.patch"


class Blocked(Exception):
    """Saved edits exist but cannot be restored: refuse to work on a clean copy until the user calls reset."""


def session_key(target: dict) -> str:
    return repo_key(Path(target["repo"])) if target.get("repo") else str(target.get("instance_id", "task"))


def _private_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    path.chmod(0o700)
    return path


class SandboxSession:
    """One sandbox for one MCP session. After every call that can change files the current patch is saved on
    the host (private, per repo or task). When the sandbox is gone - idle timeout, a dead container, a server
    restart - the next call starts a fresh one, re-applies the saved patch and says so. Only reset() discards it."""

    def __init__(self, target: dict, idle_s: float, env_factory=DockerEnv, notice: str = ""):
        self.task = target  # a task JSON or a prepared repo config: image, tests_dir, test_cmd, bug_patch
        self.idle_s = idle_s
        self.env_factory = env_factory
        self.env = None
        self.toolbox: Toolbox | None = None
        self.patch_path = cache_root() / "mcp_sessions" / session_key(target) / "patch.diff"
        self.blocked: str | None = None
        self._notices = [notice] if notice else []
        self._restart_reason = "the server was restarted" if self._saved_patch() else None
        self.last_used = time.monotonic()
        self.lock = threading.Lock()
        self._stop = threading.Event()
        self._reaper = threading.Thread(target=self._reap, daemon=True)
        self._reaper.start()

    # ------------------------------------------------------------------ saved patch
    def _saved_patch(self) -> str:
        return self.patch_path.read_text() if self.patch_path.exists() else ""

    def _save(self) -> str:
        """Save the current patch; returns a warning for the reply if that failed."""
        try:
            patch = self.env.diff()
        except SandboxError as e:
            return f"\nWARNING: your edits could not be saved on the host: {e}"
        if not patch:
            self.patch_path.unlink(missing_ok=True)
            return ""
        _private_dir(self.patch_path.parent)
        tmp = self.patch_path.with_suffix(".tmp")
        tmp.write_text(patch)
        tmp.chmod(0o600)
        tmp.replace(self.patch_path)
        return ""

    # ------------------------------------------------------------------ sandbox lifecycle
    def _alive(self) -> bool:
        return getattr(self.env, "is_alive", lambda: True)()

    def _ensure(self) -> Toolbox:
        if self.env is not None and not self._alive():
            self.env, self.toolbox = None, None
            self._restart_reason = "its container stopped unexpectedly"
        if self.env is None:
            if self.blocked:
                raise Blocked(self.blocked)
            t = self.task
            env = self.env_factory(t["image"], t["tests_dir"], t["bug_patch"]).start()
            saved = self._saved_patch()
            if saved:
                r = env.write_file(RESTORE_PATH, saved)
                if r.exit_code == 0:
                    r = env.exec(f"git apply --binary --whitespace=nowarn {RESTORE_PATH} && rm -f {RESTORE_PATH}", 60)
                if r.exit_code != 0:
                    env.close()
                    self.blocked = (f"ERROR: your saved edits in {self.patch_path} no longer apply to a fresh sandbox "
                                    f"({r.output.strip()[-400:]}). Nothing was discarded and no tool will run on a "
                                    "clean copy. Copy or apply that file yourself, then call reset to start over.")
                    raise Blocked(self.blocked)
            if self._restart_reason:
                restored = f"your edits were restored from {self.patch_path}" if saved else "there were no edits"
                self._notices.append(f"NOTE: the sandbox was restarted because {self._restart_reason}; {restored}. "
                                     "Running processes and files in /tmp are gone.")
            self._restart_reason = None
            self.env = env
            self.toolbox = Toolbox(env, t["test_cmd"], "structured")
        return self.toolbox

    def _with_notices(self, text: str) -> str:
        notes, self._notices = self._notices, []
        return "\n".join([*notes, text]) if notes else text

    def call(self, name: str, args: dict) -> str:
        with self.lock:
            self.last_used = time.monotonic()
            try:
                toolbox = self._ensure()
            except Blocked as e:
                return str(e)
            except SandboxError as e:
                return f"ERROR: could not start the sandbox: {e}"
            obs = toolbox.execute(ToolCall(f"mcp_{time.time_ns()}", name, args))
            warning = self._save() if name in CHANGING_TOOLS else ""
            self.last_used = time.monotonic()
            return self._with_notices(("ERROR: " if obs.is_error else "") + obs.content + warning)

    def diff(self) -> str:
        with self.lock:
            self.last_used = time.monotonic()
            try:
                self._ensure()
                return self._with_notices(self.env.diff() or "(no changes)")
            except Blocked as e:
                return str(e)
            except SandboxError as e:
                return f"ERROR: {e}"

    def reset(self) -> str:
        with self.lock:
            self._close()
            self.patch_path.unlink(missing_ok=True)
            self.blocked, self._restart_reason, self._notices = None, None, []
        return "Your edits were discarded. The next call starts from a clean copy of the repository."

    def reap_if_idle(self) -> None:
        with self.lock:  # a running call holds the lock, so a command is never stopped mid-way
            if self.env is not None and time.monotonic() - self.last_used > self.idle_s:
                self.close_env()

    def _reap(self) -> None:
        while not self._stop.wait(min(5.0, max(0.05, self.idle_s / 2))):
            self.reap_if_idle()

    def _close(self) -> None:
        if self.env is not None:
            self.env.close()
            self.env, self.toolbox = None, None

    def close_env(self) -> None:
        """Stop the sandbox; the saved patch stays, so the next call restores it."""
        if self.env is not None:
            self._close()
            self._restart_reason = f"it was idle for more than {self.idle_s:g} s"

    def shutdown(self) -> None:
        self._stop.set()
        with self.lock:
            self._close()


def instructions(target: dict) -> str:
    sandbox = "in an isolated Docker sandbox (no network, tests read-only)"
    if target.get("problem_statement"):
        return f"Tools operate on one Python repository {sandbox}. Issue: {target['problem_statement']}"
    return (f"Tools operate on a copy of the repository {target['name']!r} {sandbox}. Edits never touch the "
            f"original files: call diff to get the changes as a patch, which the user can apply with git apply. "
            f"Edits are saved and survive a sandbox restart; call reset only to discard them.")


def build_server(task_path: Path | None = None, idle_s: float | None = None, env_factory=DockerEnv,
                 repo: Path | None = None) -> MCPServer:
    """Serve `repo` (prepared with `patchloop mcp-prepare`) if given, else a task file (default: the toy demo)."""
    target = load_config(repo) if repo else \
        json.loads(Path(task_path or os.environ.get("PATCHLOOP_MCP_TASK", DEFAULT_TASK)).read_text())
    notice = ""
    if repo and repo_changed(target):
        notice = (f"WARNING: {target['repo']} has changed since `patchloop mcp-prepare` ran at {target['prepared_at']}. "
                  f"The sandbox holds the older copy, so the patch may not apply to your files. "
                  f"Run `patchloop mcp-prepare {target['repo']}` again to update it.")
    session = SandboxSession(
        target,
        float(idle_s if idle_s is not None else os.environ.get("PATCHLOOP_MCP_IDLE_S", 600)),
        env_factory,
        notice,
    )

    @asynccontextmanager
    async def lifespan(_server):
        try:
            yield {}
        finally:
            await anyio.to_thread.run_sync(session.shutdown)

    server = MCPServer(
        "patchloop",
        instructions=instructions(target),
        lifespan=lifespan,
    )

    async def run(name: str, **args) -> str:
        return await anyio.to_thread.run_sync(session.call, name, {k: v for k, v in args.items() if v is not None})

    @server.tool(description=TOOL_SPECS["bash"].description)
    async def bash(command: str, timeout_s: int = 60) -> str:
        return await run("bash", command=command, timeout_s=timeout_s)

    @server.tool(description=TOOL_SPECS["view_file"].description)
    async def view_file(path: str, start_line: int = 1, end_line: int | None = None) -> str:
        return await run("view_file", path=path, start_line=start_line, end_line=end_line)

    @server.tool(description=TOOL_SPECS["search"].description)
    async def search(pattern: str, path: str = ".", glob: str | None = None) -> str:
        return await run("search", pattern=pattern, path=path, glob=glob)

    @server.tool(description=TOOL_SPECS["str_replace"].description)
    async def str_replace(path: str, old_str: str, new_str: str) -> str:
        return await run("str_replace", path=path, old_str=old_str, new_str=new_str)

    @server.tool(description=TOOL_SPECS["run_tests"].description)
    async def run_tests(selector: str | None = None) -> str:
        return await run("run_tests", selector=selector)

    @server.tool(description="Show the current git diff of the sandboxed repository (your changes so far).")
    async def diff() -> str:
        return await anyio.to_thread.run_sync(session.diff)

    @server.tool(description="Discard all edits in the sandbox and the saved copy of them, and start again from a "
                             "clean copy of the repository. Nothing else discards edits.")
    async def reset() -> str:
        return await anyio.to_thread.run_sync(session.reset)

    server.session = session  # for tests
    return server


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="patchloop-mcp", description="PatchLoop's sandboxed tools over MCP (stdio).")
    p.add_argument("--repo", default=os.environ.get("PATCHLOOP_MCP_REPO"),
                   help="your repository, prepared first with `patchloop mcp-prepare PATH` (default: the toy demo)")
    args = p.parse_args(argv)
    try:
        server = build_server(repo=Path(args.repo) if args.repo else None)
    except PrepareError as e:  # stdout is the MCP channel, so errors go to stderr
        print(f"patchloop-mcp: {e}", file=sys.stderr)
        sys.exit(1)
    server.run()  # stdio


if __name__ == "__main__":
    main()
