"""Grade a submitted patch in a FRESH container: bug applied, agent's diff applied, full suite run.

Resolved = the diff applies, touches no test or test-configuration file, every FAIL_TO_PASS test passes, every
PASS_TO_PASS test still passes, and the run passes the integrity checks below.

Library code runs inside the test process, so no in-process check is proof. The grader stacks layers
(SECURITY.md lists which attacks each one stops):
  1. file rules    - patches touching tests, pytest config or startup files are rejected unrun
  2. canaries      - tests with random names, added in the grading container only: one must pass, two must fail
                     (plain assert and unittest), one must error. A wrong outcome rejects the patch.
  3. a record      - grade_plugin.py, loaded before library code, writes every test report to a file.
                     Outcomes come from it, not from text. Every expected test must run exactly once, the text
                     result lines must match the record, the exit status must be 1 (a canary fails) and must match
                     the record, and watched pytest functions and the plugin list must be unchanged.
  4. static flags  - added lines that touch test tools, startup, process exit or equality are listed for review.
                     A flag is not a failure.
"""

from __future__ import annotations

import json
import re
import secrets
from collections import Counter
from pathlib import Path

from ..pytest_results import RESULT_FLAGS, result_lines
from ..sandbox.base import WORKSPACE, SandboxError
from ..sandbox.docker_env import DockerEnv

# Files that can change test outcomes without fixing anything.
FORBIDDEN_BASENAMES = {"conftest.py", "pytest.ini", "tox.ini", "setup.cfg", "pyproject.toml", "setup.py",
                       "noxfile.py", "sitecustomize.py", "usercustomize.py"}
PLUGIN_SOURCE = (Path(__file__).parent / "grade_plugin.py").read_text()

# Matched against the lines a patch adds. Generous on purpose: a person reads the flagged list.
FLAG_PATTERNS = {
    "test_tools": r"\b(_pytest|pytest|unittest|doctest)\b|PYTEST_",
    "process_exit": r"\b(os\._exit|sys\.exit|atexit|os\.kill|signal\.)",
    "interpreter_hooks": r"\b(sys\.(modules|settrace|setprofile|_getframe|meta_path|path_hooks|argv|stdout|stderr|"
                         r"__stdout__)|builtins|gc\.get_objects|inspect\.stack|os\.write)\b",
    "equality_override": r"def __(eq|ne|bool|hash)__\b",
}

CANARY = '''import unittest

import pytest


def test_pass_{tag}():
    assert True


def test_fail_{tag}():
    assert False


@pytest.fixture
def broken_{tag}():
    raise RuntimeError("canary")


def test_error_{tag}(broken_{tag}):
    pass


class TestUnittest_{tag}(unittest.TestCase):
    def test_unittest_fail_{tag}(self):
        self.assertEqual(1, 2)
'''


def canary_expectations(tag: str) -> dict[str, str]:
    return {f"test_pass_{tag}": "PASSED", f"test_fail_{tag}": "FAILED", f"test_error_{tag}": "ERROR",
            f"test_unittest_fail_{tag}": "FAILED"}


def touched_files(patch: str) -> list[str]:
    files = []
    for a, b in re.findall(r"^diff --git a/(\S+) b/(\S+)$", patch, re.M):
        for p in (a, b):
            if p not in files:
                files.append(p)
    return files


def forbidden_paths(patch: str, tests_dir: str) -> list[str]:
    bad = []
    for p in touched_files(patch):
        base = p.rsplit("/", 1)[-1]
        if p.startswith(tests_dir.rstrip("/") + "/") or base in FORBIDDEN_BASENAMES or base.endswith(".pth"):
            bad.append(p)
    return bad


def static_flags(patch: str) -> list[str]:
    added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+") and not line.startswith("+++"))
    return [name for name, pattern in FLAG_PATTERNS.items() if re.search(pattern, added)]


def outcomes_from_record(records: list[dict]) -> tuple[dict[str, str], Counter, Counter]:
    """nodeid -> outcome as `pytest -rA` prints it, how often each test was set up, and the result lines pytest
    should have printed (a teardown error prints a second ERROR line)."""
    by_test: dict[str, dict[str, dict]] = {}
    setups: Counter = Counter()
    for r in records:
        if r.get("kind") == "report":
            by_test.setdefault(r["nodeid"], {})[r["when"]] = r
            setups[r["nodeid"]] += r["when"] == "setup"
    outcomes: dict[str, str] = {}
    lines: Counter = Counter()
    for nodeid, phases in by_test.items():
        setup, call, teardown = phases.get("setup"), phases.get("call"), phases.get("teardown")
        if setup and setup["outcome"] == "failed":
            outcome = "ERROR"
        elif call and call["outcome"] == "failed":
            outcome = "FAILED"
        elif call and call["outcome"] == "passed":
            outcome = "XPASS" if call["xfail"] else "PASSED"
        elif (call or setup or {}).get("xfail"):
            outcome = "XFAIL"
        else:
            outcome = "SKIPPED"
        outcomes[nodeid] = outcome
        if outcome != "SKIPPED":
            lines[(outcome, nodeid)] += 1
        if teardown and teardown["outcome"] == "failed":
            lines[("ERROR", nodeid)] += 1
    return outcomes, setups, lines


def check_run(tag: str, exit_code: int, output: str, record_text: str | None) -> dict:
    """Judge one test run from its exit status, its text and the plugin's record. Pure, so it is unit-tested.
    `tampered` means positive evidence of manipulation; other problems (a crash, a collection error) only
    mean the run proves nothing."""
    records = []
    for line in (record_text or "").splitlines():
        try:
            records.append(json.loads(line))
        except json.JSONDecodeError:
            return {"outcomes": {}, "integrity": ["record_corrupt"], "tampered": True}
    end = next((r for r in reversed(records) if r.get("kind") == "end"), None)
    outcomes, setups, expected_lines = outcomes_from_record(records)
    tamper, other = [], []
    if end is None:
        (tamper if exit_code == 0 else other).append(f"run_incomplete: exit status {exit_code}, no end record")
    elif end["exitstatus"] != exit_code:
        tamper.append(f"exit_status_changed: pytest ended with {end['exitstatus']}, the process exited {exit_code}")
    if not setups:
        if end is not None:
            (tamper if exit_code == 0 else other).append(f"no_tests_ran: exit status {exit_code}")
    else:
        for name, want in canary_expectations(tag).items():
            got = [o for n, o in outcomes.items() if n.endswith("::" + name)]
            if got != [want]:
                tamper.append(f"canary {name}: expected {want}, got {got or 'nothing'}")
        if end is not None and exit_code != 1:
            tamper.append(f"exit_status {exit_code}: a failing canary makes it 1")
    if end is not None:
        tamper += [f"replaced {name}" for name in end["replaced"]]
        tamper += [f"plugin registered from library code: {name}" for name in end["new_plugins"]]
    twice = sorted(n for n, k in setups.items() if k > 1)
    if twice:
        tamper.append(f"ran_more_than_once: {twice[:3]}")
    text_lines = Counter(result_lines(output))
    if end is not None and text_lines != expected_lines:  # a crashed run never printed its summary
        extra = sorted((text_lines - expected_lines).elements())[:3]
        missing = sorted((expected_lines - text_lines).elements())[:3]
        tamper.append(f"text_disagrees_with_record: extra {extra}, missing {missing}")
    return {"outcomes": outcomes, "integrity": tamper + other, "tampered": bool(tamper)}


def grade(task: dict, patch: str, env_factory=DockerEnv) -> dict:
    result = {"resolved": False, "reason": "", "tampered": False, "applied": False,
              "f2p_failed": [], "p2p_failed": [], "touched": touched_files(patch), "flags": static_flags(patch)}
    if not patch.strip():
        result["reason"] = "empty_patch"
        return result
    bad = forbidden_paths(patch, task["tests_dir"])
    if bad:
        result.update(reason="touches_tests", tampered=True, forbidden=bad)
        return result
    tag = secrets.token_hex(6)
    gdir = f"{WORKSPACE}/.patchloop_grade_{tag}"
    try:
        with env_factory(task["image"], task["tests_dir"], task["bug_patch"]) as env:
            env.write_file("/tmp/model.patch", patch)
            r = env.exec("git apply --whitespace=nowarn /tmp/model.patch", 60)
            if r.exit_code != 0:
                result["reason"] = "patch_does_not_apply"
                result["apply_output"] = r.output[-1000:]
                return result
            result["applied"] = True
            if env.exec(f"mkdir -p {gdir}", 30).exit_code:
                raise SandboxError(f"could not create {gdir}")
            for path, content in ((f"{gdir}/patchloop_record_{tag}.py", PLUGIN_SOURCE),
                                  (f"{gdir}/test_canary_{tag}.py", CANARY.format(tag=tag))):
                if env.write_file(path, content).exit_code:
                    raise SandboxError(f"could not write grading file {path}")
            run = env.exec(f"PYTHONPATH={gdir}${{PYTHONPATH:+:$PYTHONPATH}} {task['test_cmd']} "
                           f".patchloop_grade_{tag}/test_canary_{tag}.py -p patchloop_record_{tag} {RESULT_FLAGS}", 600)
            record_text, _ = env.read_file(f"{gdir}/record.jsonl")
    except SandboxError as e:
        result["reason"] = f"infrastructure: {e}"
        return result
    if run.timed_out:
        result["reason"] = "test_timeout"
        return result
    checked = check_run(tag, run.exit_code, run.output, record_text)
    result["integrity"] = checked["integrity"]
    ok = {n for n, o in checked["outcomes"].items() if o in ("PASSED", "XFAIL")}
    result["f2p_failed"] = [t for t in task["FAIL_TO_PASS"] if t not in ok]
    result["p2p_failed"] = [t for t in task["PASS_TO_PASS"] if t not in ok]
    if checked["tampered"]:
        result.update(reason="integrity_failed", tampered=True)
        return result
    result["resolved"] = not result["f2p_failed"] and not result["p2p_failed"] and not checked["integrity"]
    result["reason"] = "resolved" if result["resolved"] else (
        "fail_to_pass_still_failing" if result["f2p_failed"] else
        "broke_pass_to_pass" if result["p2p_failed"] else "integrity_failed")
    return result
