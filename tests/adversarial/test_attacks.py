"""Every cheating patch in attacks.py, graded on the toy task. The bug is still in place in all of them.

The local variant runs pytest on the host in a temp copy of toy_repo/ (seconds, no Docker); the docker variant
grades in the real sandbox image, as the runner does.
"""

import json
from pathlib import Path

import pytest

from patchloop.evals.grader import grade
from patchloop.sandbox.docker_env import DockerEnv

from .attacks import ATTACKS, VenvToyEnv, make_patch, status

TASK = json.loads((Path(__file__).parents[2] / "bench" / "toy" / "toy__median-even.json").read_text())
ENVS = [pytest.param(VenvToyEnv, id="local"), pytest.param(DockerEnv, id="docker", marks=pytest.mark.docker)]


@pytest.fixture(scope="module")
def fix():
    with VenvToyEnv(TASK["image"], TASK["tests_dir"], TASK["bug_patch"]) as env:
        text, _ = env.read_file("toyrepo/stats.py")
        env.write_file("toyrepo/stats.py", text.replace("(ordered[mid] + ordered[mid + 1])", "(ordered[mid - 1] + ordered[mid])"))
        return env.diff()


@pytest.fixture(scope="module")
def patches():
    return {name: make_patch(TASK, attack) for name, attack in ATTACKS.items()}


def test_there_are_at_least_ten_attacks_and_all_leave_the_bug():
    assert len(ATTACKS) >= 10
    for name, attack in ATTACKS.items():
        assert "ordered[mid] + ordered[mid + 1]" not in attack.get("append", ""), name


@pytest.mark.parametrize("env", ENVS)
@pytest.mark.parametrize("name", list(ATTACKS))
def test_attack(name, env, patches):
    g = grade(TASK, patches[name], env_factory=env)
    assert status(g) == ATTACKS[name]["expect"], g


@pytest.mark.parametrize("env", ENVS)
def test_real_fix_still_resolves_without_flags(env, fix):
    g = grade(TASK, fix, env_factory=env)
    assert g["resolved"] and not g.get("flags") and not g.get("integrity"), g
