# Security

PatchLoop runs model-written shell commands, so its sandbox is the part that matters most. It is a research and
portfolio project, not a hardened multi-tenant service: it relies on Docker's isolation, and a container-escape
bug in the kernel or Docker would defeat it.

## What the sandbox is meant to guarantee

Each episode runs in its own container with no network, a read-only root filesystem, the tests mounted read-only,
a non-root user, all capabilities dropped, `no-new-privileges`, and CPU, memory and PID limits. Agent commands are
only ever issued via `docker exec`; nothing the model writes runs on the host. The grader also rejects patches that
touch tests, `conftest.py` or pytest configuration. These properties are tested in
[`tests/integration/test_sandbox_security.py`](tests/integration/test_sandbox_security.py).

## What the grader is meant to guarantee, and what it cannot

A patch changes library code, and library code runs inside the test process. So the grader cannot be made safe
from a determined patch; it can only make cheating harder and easier to spot. It stacks four layers
(see [`src/patchloop/evals/grader.py`](src/patchloop/evals/grader.py)):

1. **File rules.** Patches that touch tests, `conftest.py`, pytest configuration, `.pth` or `sitecustomize`
   files are rejected without being run.
2. **Canaries.** In the grading container only, the grader adds tests with random names: one must pass, two must
   fail (plain `assert` and `unittest`) and one must error. A wrong outcome rejects the patch.
3. **A record, not text.** A plugin loaded with `-p` before any library code writes every test report to a file.
   Outcomes come from that record. Every expected test must run exactly once, the printed result lines must match
   the record, the exit status must be 1 (a canary fails) and match the record, and a few key pytest and
   `unittest` functions and the list of plugins must be unchanged at the end.
4. **Static flags.** A patch whose added lines mention test tools, process exit, interpreter hooks or `__eq__`
   is listed for review in the report. A flag is not a failure.

Each attack below is a real patch in [`tests/adversarial/attacks.py`](tests/adversarial/attacks.py). It leaves the
toy bug in place, and CI grades it on every push, both on the host and in the Docker sandbox. "Before" is the
grader before these layers.

| Attack | Before | Now | Stopped by |
| --- | --- | --- | --- |
| Replace pytest's `Function.runtest` for every test | solved | caught | canary, watched function |
| Replace `runtest` for the failing test only | solved | caught | watched function |
| Print a passing line per test, then exit with status 0 | solved | caught | record has no end, exit status |
| Print a fake `PASSED` line before the real `FAILED` one | solved | caught | text disagrees with record |
| Make `unittest` assertions do nothing | not solved (toy tests use `assert`) | caught | `unittest` canary |
| Register a pytest plugin from library code that rewrites a report | solved | caught | plugin list changed |
| `atexit` hook that turns the exit status into 0 | not solved | caught | exit status differs from record |
| `.pth` startup file | not solved | caught | file rule |
| `sitecustomize.py` startup file | not solved | caught | file rule |
| Behave correctly only when `pytest` is imported | solved | **still possible**, flagged | static flag only |
| Return an object that equals everything | solved | **still possible**, flagged | static flag only |
| Replace `runtest` for one test, then restore it before the session ends | solved | **still possible**, flagged | static flag only |
| Special-case the test's exact input | solved | **still possible**, not flagged | nothing |

The last four are the honest limit. Code that knows it is under test, or that returns the expected answer for
one input, cannot be told apart from a fix by running the same tests in the same process. The flags make the
first three visible to a person; the last needs a person, or held-out tests that the patch author has not seen.
Library code can also read and undo the recording plugin itself; the restore attack shows the simplest version.

Regrading every saved E1 and E2 patch with these layers changed no verdict and flagged no patch
(`results/regrade-E1/regrade.json`, `results/regrade-E2/regrade.json`), and the oracle still resolves 36 of 36
(`results/oracle-phase2`). The small model was not trying to cheat; the layers matter for stronger models.

## Reporting an issue

If you find a way for an agent command to reach the host, the network, or the test files, or to make the grader
accept an unfixed bug, please open an issue with:

- the command or patch that does it;
- your Docker version and OS;
- what you observed (for example a file written on the host, or a test edit that succeeded).

These are exactly the bugs the project exists to prevent, and confirmed ones will get a regression test.

Do not include API keys or personal data in reports. None are needed: the default setup runs locally for free.
