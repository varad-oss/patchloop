"""Grade every saved patch of a finished run again with the current grader, into a NEW results folder.

The source run is only read. Each new episode record keeps the old grade as `grade_before`, and
results/<dst>/regrade.json lists every episode whose verdict changed and every flagged patch.
"""

from __future__ import annotations

import json
import subprocess
from concurrent.futures import ThreadPoolExecutor

from ..agent.trajectory import read_trajectory
from ..config import RESULTS_DIR, ROOT
from .grader import grade
from .metrics import classify_failure
from .runner import episode_key, load_episodes


def regrade_episode(ep: dict, task: dict, src: str) -> dict:
    g = grade(task, ep["patch"])
    if ep.get("tampered"):  # the tests changed during the episode: the runner's override still applies
        g.update(resolved=False, tampered=True, reason="tests_changed_during_episode")
    rec = {**ep, "grade": g, "grade_before": ep["grade"]}
    tpath = RESULTS_DIR / src / "trajectories" / f"{episode_key(task, ep['trial'])}.jsonl"
    rec["failure_class"] = None if g["resolved"] else classify_failure(
        rec, task, read_trajectory(tpath) if tpath.exists() else [])
    return rec


def regrade_run(src: str, dst: str, tasks: dict[str, dict], concurrency: int = 4, log=print) -> dict:
    if src == dst:
        raise SystemExit("regrade writes a new run; --to must differ from --from")
    out = RESULTS_DIR / dst / "episodes"
    out.mkdir(parents=True, exist_ok=True)
    commit = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    cfg = json.loads((RESULTS_DIR / src / "config.json").read_text())
    cfg.update(run_id=dst, regraded_from=src, grader_commit=commit)
    (RESULTS_DIR / dst / "config.json").write_text(json.dumps(cfg, indent=2))
    todo = [e for e in load_episodes(src) if not (out / f"{episode_key(e, e['trial'])}.json").exists()]
    log(f"{dst}: regrading {len(todo)} episodes of {src}")

    def one(ep: dict) -> None:
        rec = regrade_episode(ep, tasks[ep["instance_id"]], src)
        (out / f"{episode_key(ep, ep['trial'])}.json").write_text(json.dumps(rec, indent=2, default=str))
        log(f"  {ep['instance_id']}: {ep['grade']['resolved']} -> {rec['grade']['resolved']} "
            f"({rec['grade']['reason']}) flags={rec['grade']['flags']}")

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        list(pool.map(one, todo))
    eps = load_episodes(dst)
    summary = {
        "source": src, "grader_commit": commit, "episodes": len(eps),
        "resolved_before": sum(e["grade_before"]["resolved"] for e in eps),
        "resolved_after": sum(e["grade"]["resolved"] for e in eps),
        "changed": [{"instance_id": e["instance_id"], "trial": e["trial"], "before": e["grade_before"]["reason"],
                     "after": e["grade"]["reason"], "integrity": e["grade"].get("integrity", [])}
                    for e in eps if e["grade"]["resolved"] != e["grade_before"]["resolved"]],
        "flagged": [{"instance_id": e["instance_id"], "trial": e["trial"], "resolved": e["grade"]["resolved"],
                     "flags": e["grade"]["flags"]} for e in eps if e["grade"].get("flags")],
    }
    (RESULTS_DIR / dst / "regrade.json").write_text(json.dumps(summary, indent=2))
    return summary
