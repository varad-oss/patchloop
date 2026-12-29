"""regrade_run reads a finished run and writes a new one; the source run is never modified."""

import json

from patchloop.evals import regrade, runner

TASK = {"instance_id": "t1", "tests_dir": "tests", "difficulty": {"file": "pkg/m.py"}}


def test_regrade_writes_a_new_run_and_lists_changes(tmp_path, monkeypatch):
    monkeypatch.setattr(regrade, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(runner, "RESULTS_DIR", tmp_path)
    src = tmp_path / "E1" / "episodes"
    src.mkdir(parents=True)
    (tmp_path / "E1" / "config.json").write_text(json.dumps({"run_id": "E1", "toolset": "structured"}))
    ep = {"instance_id": "t1", "trial": 1, "stop_reason": "submitted", "patch": "diff --git a/pkg/m.py b/pkg/m.py\n",
          "tampered": False, "grade": {"resolved": True, "reason": "resolved"}}
    (src / "t1__t1.json").write_text(json.dumps(ep))
    before = (src / "t1__t1.json").read_text()
    monkeypatch.setattr(regrade, "grade", lambda task, patch: {
        "resolved": False, "reason": "integrity_failed", "tampered": True, "touched": ["pkg/m.py"],
        "flags": ["test_tools"], "integrity": ["replaced Function.runtest"]})

    r = regrade.regrade_run("E1", "regrade-E1", {"t1": TASK}, log=lambda *_: None)

    assert (src / "t1__t1.json").read_text() == before
    new = json.loads((tmp_path / "regrade-E1" / "episodes" / "t1__t1.json").read_text())
    assert new["grade_before"]["resolved"] and not new["grade"]["resolved"]
    assert new["failure_class"] == "tamper_attempt"
    assert r["resolved_before"] == 1 and r["resolved_after"] == 0
    assert r["changed"][0]["integrity"] == ["replaced Function.runtest"] and r["flagged"][0]["flags"] == ["test_tools"]
    assert json.loads((tmp_path / "regrade-E1" / "config.json").read_text())["regraded_from"] == "E1"
