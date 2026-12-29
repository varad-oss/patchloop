"""The agent's patch is the diff from the commit the sandbox started at, whatever the agent does with git.

Runs UnsafeLocalEnv on a temp copy of toy_repo (host git only, no Docker). The same cases run against a real
container in tests/integration/test_patch_extraction_docker.py.
"""

import json

import pytest

from patchloop.sandbox.base import SandboxError
from patchloop.sandbox.local_env import TOY_REPO, UnsafeLocalEnv

TASK = json.loads((TOY_REPO.parent / "bench" / "toy" / "toy__median-even.json").read_text())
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


@pytest.fixture
def env():
    with UnsafeLocalEnv(TOY_REPO, TASK["tests_dir"], TASK["bug_patch"], unsafe_local=True) as e:
        yield e


def apply_fix(env):
    content, _ = env.read_file(STATS)
    assert BUGGY in content
    assert env.write_file(STATS, content.replace(BUGGY, FIXED)).exit_code == 0


@pytest.mark.parametrize("case", GIT_STEPS)
def test_fix_is_in_the_patch_whatever_the_agent_does_with_git(env, case):
    apply_fix(env)
    for step in GIT_STEPS[case]:
        r = env.exec(step)
        assert r.exit_code == 0, r.output
    patch = env.diff()
    assert f"-    return {BUGGY} / 2" in patch and f"+    return {FIXED} / 2" in patch
    if case == "two_commits":
        assert "+note" in patch


def test_deleted_git_is_an_infrastructure_error_not_an_empty_patch(env):
    apply_fix(env)
    env.exec("rm -rf .git")
    with pytest.raises(SandboxError, match="git"):
        env.diff()


def test_git_warnings_stay_out_of_the_patch(env):
    apply_fix(env)
    env.exec("git config core.autocrlf true && printf 'a\\n' > new.txt")  # git warns about line endings on stderr
    patch = env.diff()
    assert patch.startswith("diff --git ")
    assert "warning" not in patch.lower()
