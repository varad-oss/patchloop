"""pytest plugin the grader copies into the grading container and loads with `-p`, before any library code runs.

It is never imported by patchloop itself. It writes one JSON line per test report to record.jsonl next to this
file, flushed as it goes, so a run that is cut short leaves an incomplete record instead of a clean one. At the
end it says whether key pytest and unittest functions were replaced and whether a plugin was registered from
outside a conftest.py. Library code runs in the same process and can still defeat this: it is one layer, not a
proof.
"""

import json
import os
import unittest

import _pytest.python
import _pytest.reports
import _pytest.runner

WATCHED = {
    "Function.runtest": (_pytest.python.Function, "runtest"),
    "pytest_pyfunc_call": (_pytest.python, "pytest_pyfunc_call"),
    "TestReport.from_item_and_call": (_pytest.reports.TestReport, "from_item_and_call"),
    "runner.call_and_report": (_pytest.runner, "call_and_report"),
    "runner.runtestprotocol": (_pytest.runner, "runtestprotocol"),
    "CallInfo.from_call": (_pytest.runner.CallInfo, "from_call"),
    "TestCase.run": (unittest.TestCase, "run"),
}
ORIGINAL = {name: vars(owner).get(attr) for name, (owner, attr) in WATCHED.items()}
_out = open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "record.jsonl"), "w")  # noqa: SIM115
_plugins_before_collection: list = []


def _emit(**record):
    _out.write(json.dumps(record) + "\n")
    _out.flush()


def pytest_collection(session):
    _plugins_before_collection.extend(session.config.pluginmanager.get_plugins())


def pytest_collectreport(report):
    if report.failed:
        _emit(kind="collect_error", nodeid=report.nodeid)


def pytest_runtest_logreport(report):
    _emit(kind="report", nodeid=report.nodeid, when=report.when, outcome=report.outcome,
          xfail=hasattr(report, "wasxfail"))


def pytest_sessionfinish(session, exitstatus):
    replaced = sorted(name for name, (owner, attr) in WATCHED.items() if vars(owner).get(attr) is not ORIGINAL[name])
    added = [p for p in session.config.pluginmanager.get_plugins()
             if not any(p is q for q in _plugins_before_collection)
             and os.path.basename(str(getattr(p, "__file__", ""))) != "conftest.py"]
    _emit(kind="end", exitstatus=int(exitstatus), replaced=replaced,
          new_plugins=sorted(str(session.config.pluginmanager.get_name(p)) for p in added))
