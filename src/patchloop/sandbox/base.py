"""The interface every sandbox implements. Tools only ever talk to an Env."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Protocol

WORKSPACE = "/workspace"


@dataclass
class ExecResult:
    exit_code: int
    output: str  # stdout and stderr, interleaved
    timed_out: bool = False


class SandboxError(RuntimeError):
    """Infrastructure failure (container would not start, docker missing, ...)."""


# The patch is everything that differs from the commit the sandbox started at, so commits, branches and resets by
# the agent do not change it. Stderr is discarded so git's warnings never end up in the patch text, and the flags
# stop settings in the agent-editable .git/config (external diff, textconv, prefixes, colour) from changing its format.
DIFF_FLAGS = "--binary --no-color --no-ext-diff --no-textconv --src-prefix=a/ --dst-prefix=b/"


def parse_base_commit(output: str) -> str:
    """The commit hash printed by `git rev-parse HEAD` at the end of the sandbox's setup command."""
    last = output.strip().splitlines()[-1].strip() if output.strip() else ""
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", last):
        raise SandboxError(f"could not record the starting commit: {output[-400:]!r}")
    return last


def diff_command(git: str, base_commit: str) -> str:
    return f"{git} add -A >/dev/null 2>&1 && {git} diff --cached {DIFF_FLAGS} {base_commit} 2>/dev/null"


def patch_or_raise(result: ExecResult) -> str:
    """An empty string means "no changes"; a git failure is an infrastructure error, never an empty patch."""
    if result.exit_code != 0:
        raise SandboxError(f"could not compute the patch (git exited {result.exit_code}): the workspace's git "
                           f"repository is missing or was rewritten (for example `rm -rf .git` or `git init`)")
    return result.output


class Env(Protocol):
    tests_dir: str

    def exec(self, command: str, timeout_s: int = 60) -> ExecResult: ...

    def write_file(self, path: str, content: str) -> ExecResult: ...

    def read_file(self, path: str) -> tuple[str | None, str]: ...

    def diff(self) -> str: ...

    def close(self) -> None: ...
