"""`patchloop doctor [REPO]`: check what the sandbox and the MCP server need, and say how to fix each problem.

It only reads: it runs `docker version` and `docker image inspect` on the host and looks at files. Exit status 1
if any check fails.
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .mcp_server.prepare import PrepareError, config_path, load_config, repo_changed
from .mcp_server.server import session_key
from .sandbox.docker_env import cache_root, snapshot_dir

TOY_IMAGE = "patchloop/toy:latest"


@dataclass
class Check:
    name: str
    status: str  # ok | warn | fail
    detail: str
    fix: str = ""


def _docker(run: Callable, *args: str) -> subprocess.CompletedProcess:
    try:
        return run(["docker", *args], capture_output=True, text=True, timeout=30, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return subprocess.CompletedProcess(["docker", *args], 1, "", str(e))


def check_docker(run: Callable, which: Callable = shutil.which) -> list[Check]:
    if not which("docker"):
        return [Check("docker installed", "fail", "the docker command was not found",
                      "Install Docker Desktop (macOS, Windows) or Docker Engine (Linux), then open a new terminal.")]
    r = _docker(run, "version", "--format", "{{.Server.Version}}")
    if r.returncode != 0:
        err = (r.stderr or r.stdout).strip()
        if "permission denied" in err.lower():
            return [Check("docker running", "fail", err[-300:],
                          "Your user may not use the Docker socket. On Linux: sudo usermod -aG docker $USER, "
                          "then log out and in again.")]
        return [Check("docker running", "fail", err[-300:] or "the Docker daemon did not answer",
                      "Start Docker Desktop, or on Linux: sudo systemctl start docker.")]
    return [Check("docker running", "ok", f"server {r.stdout.strip()}")]


def check_target(repo: Path | None, run: Callable) -> list[Check]:
    if repo is None:
        image, tests, fix = TOY_IMAGE, None, "Build the demo images: make images"
        cfg = {"image": TOY_IMAGE, "tests_dir": "tests", "instance_id": "toy__median-even"}
        out = []
    else:
        try:
            cfg = load_config(repo)
        except PrepareError as e:
            return [Check("repository prepared", "fail", str(e), f"Run: patchloop mcp-prepare {repo}")]
        image, fix = cfg["image"], f"Run: patchloop mcp-prepare {repo}"
        tests = Path(cfg["repo"]) / cfg["tests_dir"]
        out = [Check("repository prepared", "ok", f"{config_path(repo)} ({cfg['prepared_at']})")]
        if not tests.is_dir():
            out.append(Check("tests folder", "fail", f"{tests} does not exist",
                             f"Run: patchloop mcp-prepare {repo} --tests-dir <folder with your tests>"))
        else:
            out.append(Check("tests folder", "ok", str(tests)))
        if repo_changed(cfg):
            out.append(Check("repository unchanged", "warn", f"{cfg['repo']} changed since it was prepared, so a "
                             "patch from the sandbox may not apply", fix))
    if _docker(run, "image", "inspect", image).returncode != 0:
        out.append(Check("sandbox image", "fail", f"{image} not found", fix))
    else:
        out.append(Check("sandbox image", "ok", image))
    out += check_permissions(cfg)
    return out


def check_permissions(cfg: dict) -> list[Check]:
    out = []
    root = cache_root()
    try:
        root.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=root):
            pass
        out.append(Check("cache folder writable", "ok", str(root)))
    except OSError as e:
        out.append(Check("cache folder writable", "fail", f"{root}: {e}",
                         f"Make it yours (sudo chown -R $USER {root}) or set PATCHLOOP_CACHE to a folder you own."))
    snap = snapshot_dir(cfg["image"], cfg["tests_dir"])
    if snap.exists():
        unreadable = [p for p in snap.rglob("*") if not p.is_symlink() and (p.stat().st_mode & 0o004) == 0]
        if unreadable:
            out.append(Check("tests snapshot readable", "fail", f"{len(unreadable)} files in {snap} are not "
                             "world-readable, so the sandbox user cannot read them",
                             f"Delete the snapshot so it is rebuilt: rm -rf {snap}"))
        else:
            out.append(Check("tests snapshot readable", "ok", str(snap)))
    saved = cache_root() / "mcp_sessions" / session_key(cfg) / "patch.diff"
    if saved.exists():
        private = (saved.stat().st_mode & 0o077) == 0 and (saved.parent.stat().st_mode & 0o077) == 0
        out.append(Check("saved edits", "ok" if private else "warn",
                         f"{saved} will be restored on the next MCP call" + ("" if private else ", but others can read it"),
                         "" if private else f"chmod 700 {saved.parent} && chmod 600 {saved}"))
    return out


def run_doctor(repo: Path | None = None, run: Callable = subprocess.run, which: Callable = shutil.which,
               log=print) -> int:
    checks = check_docker(run, which)
    if all(c.status == "ok" for c in checks):
        checks += check_target(repo, run)
    marks = {"ok": "ok  ", "warn": "warn", "fail": "FAIL"}
    for c in checks:
        log(f"[{marks[c.status]}] {c.name}: {c.detail}")
        if c.fix:
            log(f"       fix: {c.fix}")
    failed = sum(c.status == "fail" for c in checks)
    log("all checks passed" if not failed else f"{failed} check(s) failed")
    return 1 if failed else 0

