"""Patch extraction against a real container: the fix survives the agent's commits, branches and a deleted .git."""

import json
from pathlib import Path

import pytest

from patchloop.sandbox.base import SandboxError
from patchloop.sandbox.docker_env import DockerEnv

pytestmark = pytest.mark.docker
TASK = json.loads((Path(__file__).parents[2] / "bench" / "toy" / "toy__median-even.json").read_text())
STATS = "/workspace/toyrepo/stats.py"
BUGGY, FIXED = "(ordered[mid] + ordered[mid + 1])", "(ordered[mid - 1] + ordered[mid])"
GIT = "git -c user.name=agent -c user.email=agent@localhost"
GIT_STEPS = {
    "no_commit": [],
    "one_commit": [f"{GIT} commit -qam fix"],
    "two_commits": [f"{GIT} commit -qam fix", "echo note > notes.txt", f"{GIT} add notes.txt",
                    f"{GIT} commit -qm notes"],
    "new_branch": [f"{GIT} switch -qc wip", f"{GIT} commit -qam fix"],
}


def fixed_env():
    env = DockerEnv(TASK["image"], TASK["tests_dir"], TASK["bug_patch"]).start()
    content, _ = env.read_file(STATS)
    assert env.write_file(STATS, content.replace(BUGGY, FIXED)).exit_code == 0
    return env


@pytest.mark.parametrize("case", GIT_STEPS)
def test_fix_is_in_the_patch_whatever_the_agent_does_with_git(case):
    env = fixed_env()
    try:
        for step in GIT_STEPS[case]:
            r = env.exec(step)
            assert r.exit_code == 0, r.output
        patch = env.diff()
    finally:
        env.close()
    assert f"-    return {BUGGY} / 2" in patch and f"+    return {FIXED} / 2" in patch


def test_deleted_git_is_an_infrastructure_error():
    env = fixed_env()
    try:
        env.exec("rm -rf .git")
        with pytest.raises(SandboxError, match="git"):
            env.diff()
    finally:
        env.close()
