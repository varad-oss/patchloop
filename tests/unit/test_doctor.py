"""patchloop doctor with stubbed docker commands: each problem gets a fix."""

import subprocess

import pytest

from patchloop.doctor import run_doctor
from patchloop.mcp_server import prepare as prep


@pytest.fixture(autouse=True)
def cache(tmp_path, monkeypatch):
    monkeypatch.setenv("PATCHLOOP_CACHE", str(tmp_path / "cache"))


def docker(version_ok=True, image_ok=True, err="Cannot connect to the Docker daemon"):
    def run(argv, **kw):
        if argv[1] == "version":
            return subprocess.CompletedProcess(argv, 0 if version_ok else 1, "29.4.2\n", "" if version_ok else err)
        if argv[1] == "image":
            return subprocess.CompletedProcess(argv, 0 if image_ok else 1, "", "")
        return subprocess.CompletedProcess(argv, 0, "", "")
    return run


def doctor(repo=None, **kw):
    lines = []
    code = run_doctor(repo, run=docker(**kw), which=lambda _: "/usr/bin/docker", log=lines.append)
    return code, "\n".join(lines)


def test_all_good_for_the_demo():
    code, out = doctor()
    assert code == 0 and "all checks passed" in out


def test_missing_docker_and_stopped_daemon_say_how_to_fix():
    lines = []
    assert run_doctor(run=docker(), which=lambda _: None, log=lines.append) == 1
    assert "Install Docker" in "\n".join(lines)
    code, out = doctor(version_ok=False)
    assert code == 1 and "Start Docker Desktop" in out
    code, out = doctor(version_ok=False, err="permission denied while trying to connect")
    assert "usermod -aG docker" in out


def test_missing_image_and_unprepared_repo(tmp_path):
    code, out = doctor(image_ok=False)
    assert code == 1 and "make images" in out
    repo = tmp_path / "proj"
    (repo / "tests").mkdir(parents=True)
    code, out = doctor(repo)
    assert code == 1 and "patchloop mcp-prepare" in out


def test_prepared_repo_checks_tests_folder_and_changes(tmp_path):
    repo = tmp_path / "proj"
    (repo / "tests").mkdir(parents=True)
    prep.prepare(repo, run=lambda argv, **kw: subprocess.CompletedProcess(argv, 0), log=lambda *_: None)
    code, out = doctor(repo)
    assert code == 0, out
    (repo / "new.py").write_text("x = 1\n")
    (repo / "tests").rmdir()
    code, out = doctor(repo)
    assert code == 1 and "[FAIL] tests folder" in out and "[warn] repository unchanged" in out
