"""Try `mcp-prepare` and the MCP session on a real repository and record what happened, step by step.

python scripts/try_mcp_repo.py CHECKOUT OUT.json   (used by .github/workflows/real-repos.yml; needs Docker)
No model is involved: it runs the tests once, makes a one-line edit, reads it back with diff, and stops.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from patchloop.doctor import run_doctor
from patchloop.mcp_server.prepare import PrepareError, prepare
from patchloop.mcp_server.server import build_server


def main(repo: Path, out: Path) -> int:
    rec: dict = {"repo": str(repo), "commit": subprocess.run(["git", "-C", str(repo), "rev-parse", "HEAD"],
                                                              capture_output=True, text=True).stdout.strip()}
    t0 = time.monotonic()
    try:
        cfg = prepare(repo)
        rec["prepare"] = {"ok": True, "tests_dir": cfg["tests_dir"], "s": round(time.monotonic() - t0)}
    except PrepareError as e:
        rec["prepare"] = {"ok": False, "error": str(e), "s": round(time.monotonic() - t0)}
        out.write_text(json.dumps(rec, indent=2))
        return 0
    lines: list[str] = []
    rec["doctor"] = {"exit": run_doctor(repo, log=lines.append), "output": lines}
    server = build_server(repo=repo, idle_s=600)
    s = server.session
    try:
        t1 = time.monotonic()
        rec["run_tests"] = {"reply": s.call("run_tests", {})[-1500:], "s": round(time.monotonic() - t1)}
        target = s.call("bash", {"command": "git ls-files '*.py' | grep -v -e '^tests/' -e '/tests/' | head -1"})
        path = target.split("\n")[-1].strip() or target.strip()
        rec["edit"] = {"file": path, "reply": s.call("bash", {"command": f"echo '# patchloop' >> {path}"})[-300:]}
        diff = s.diff()
        rec["diff_has_edit"] = "+# patchloop" in diff
        rec["saved_patch"] = s.patch_path.exists()
        rec["reset"] = s.reset()
    finally:
        s.shutdown()
    out.write_text(json.dumps(rec, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main(Path(sys.argv[1]).resolve(), Path(sys.argv[2])))
