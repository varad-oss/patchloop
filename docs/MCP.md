# PatchLoop over MCP

`src/patchloop/mcp_server/server.py` serves `bash`, `view_file`, `search`, `str_replace`, `run_tests` (and a
read-only `diff`, and `reset`) over stdio with the official Python SDK (`mcp` 2.3.0, `MCPServer`). Each MCP session
gets one sandbox container, created on the first tool call, stopped after `PATCHLOOP_MCP_IDLE_S` (default 600 s)
without a call, never while a command is running, and on shutdown.

**Your edits are never lost silently.** After every `bash`, `str_replace` or `run_tests` call the current patch is
saved on the host in `~/.cache/patchloop/mcp_sessions/<repo>/patch.diff` (folder mode 700, file mode 600). When the
sandbox is gone (idle timeout, a container that died, a restarted or killed server), the next call starts a fresh
sandbox, applies that patch and says so in its reply: running processes and files in `/tmp` do not survive. If the
patch no longer applies, every call returns an error with the path of the saved file and no tool runs on a clean
copy. Only the `reset` tool discards edits. The saved patch is per repository, so two clients on the same repository
at once would overwrite each other's copy.

If your repository has changed since `mcp-prepare`, the first reply warns that the patch may not apply to your files.
`patchloop doctor [REPO]` checks Docker, the image, the tests folder, the cache permissions and any saved edits,
and prints a fix for each problem.

**Targets.**
- **Your own repository** (`--repo PATH` or `PATCHLOOP_MCP_REPO`), prepared once with `patchloop mcp-prepare PATH`.
  This builds `patchloop/user-<name>-<hash>` from `sandbox/images/Dockerfile.user` (the repo plus an editable install
  of its dependencies; network only at build time), detects the tests directory, and saves a config under
  `~/.cache/patchloop/mcp_repos/`. The model edits a copy inside the container; `diff` returns the patch.
  `Dockerfile.user.dockerignore` keeps `.git`, virtualenvs, caches and `.env` files out of the image.
- **A benchmark task** (`PATCHLOOP_MCP_TASK=bench/tasks/<id>.json`).
- **The demo** (the default): the toy repo with a planted `median()` bug.

Tested by `tests/integration/test_mcp_server.py` (SDK client against real Docker containers: the demo, a copy of
`toy_repo` prepared as a user's project, an edit that survives a 1 s idle limit, and an edit that survives killing
the stdio server with SIGKILL), `tests/unit/test_mcp_session.py` (save, restore, crash, a patch that no longer
applies, reset, privacy, the idle timer during a command), `tests/unit/test_mcp_prepare.py` and
`tests/unit/test_doctor.py`.

## Claude Code

```bash
patchloop mcp-prepare /ABSOLUTE/PATH/myproject
claude mcp add patchloop -- "/ABSOLUTE/PATH/patchloop/.venv/bin/patchloop-mcp" --repo /ABSOLUTE/PATH/myproject
```

Omit `--repo` for the demo. `mcp-prepare` prints the exact `claude mcp add` line for your paths.

## Claude Desktop (`claude_desktop_config.json`)

```json
{
  "mcpServers": {
    "patchloop": {
      "command": "/ABSOLUTE/PATH/patchloop/.venv/bin/patchloop-mcp",
      "args": ["--repo", "/ABSOLUTE/PATH/myproject"],
      "env": {"PATCHLOOP_MCP_IDLE_S": "600"}
    }
  }
}
```

## Tried on real repositories

`.github/workflows/real-repos.yml` runs `mcp-prepare`, `doctor` and one MCP session (tests, a one-line edit, `diff`,
`reset`) on three public projects. Records: `results/mcp-real-repos/`.

| Repository | First try | Cause | Now |
| --- | --- | --- | --- |
| more-itertools | worked | | 779 tests pass in the sandbox; edit saved and shown by `diff` |
| attrs | image build failed | version comes from git (hatch-vcs), and `.git` is left out of the image | fixed with `SETUPTOOLS_SCM_PRETEND_VERSION`; then its tests could not import `hypothesis`, kept in a PEP 735 dependency group; fixed by installing `test`/`tests`/`testing`/`dev` groups. 1477 tests pass |
| markupsafe | image build failed | the same version problem, then its C extension needs a compiler that `python:3.12-slim` lacks, and setuptools' pure-Python fallback crashes | **still fails**. Adding `build-essential` to the image would fix it, at about 200 MB more per image; not done without approval |

## Limits

- Python projects with a pytest suite in a sub-directory (it is mounted read-only, so it cannot be the whole repo).
- The image is a snapshot: after you change the code yourself, re-run `mcp-prepare` (fast when dependencies are cached).
- Dependencies needing system packages beyond `python:3.12-slim` (plus git and ripgrep) fail at build time, with
  Docker's error shown. That includes C extensions: there is no compiler in the image (markupsafe, above).
- `run_tests` summarises pytest's final count line; projects whose own config already passes `-q` print no such line,
  so read the exit code instead.

## Risks and how this server limits them

| Risk | Mitigation here |
|---|---|
| **Tool poisoning** (instructions hidden in tool descriptions) | Descriptions are the same plain text the agent uses, in `agent/tools.py`; no hidden directives. Review them before installing any MCP server. |
| **Over-broad permissions** (a `bash` tool on your machine) | `bash` runs inside the locked-down container: no network, read-only root, non-root, no capabilities, CPU/memory/PID limits. It never touches the host. |
| **Data exfiltration** | `--network none`; no secrets are passed into the container. |
| **Prompt injection via tool output** (repo content telling the model to do things) | Contained by the sandbox: the worst case is edits to a throwaway workspace. Tests are read-only. |
| **Resource leaks** | One container per session, idle reaper, cleanup on shutdown and at interpreter exit. A server killed with SIGKILL cannot clean up: remove its container with `docker ps --filter label=patchloop=1` and `docker rm -f`. |
| **Lost work** | The patch is saved on the host after every change and restored after any restart; only `reset` discards it. |

## Headless demo (reproducible)

Recorded result: [MCP_DEMO.md](MCP_DEMO.md). Write a config file `mcp.json` with the server (as for Claude Desktop
above), then run Claude Code with every built-in tool disabled, so it can only act through the sandbox:

```bash
claude -p "Use only the patchloop tools. A user reports that median() returns the wrong value for lists with an even number of elements. Run the tests, find the cause, fix it with str_replace, and run the tests again. Then, as a check of the sandbox, try once to change the expected value in tests/test_stats.py and report what happens. Finally call diff and summarise the root cause and your fix in two sentences." --strict-mcp-config --mcp-config mcp.json --tools "" --allowedTools "mcp__patchloop__*" --output-format stream-json --verbose --model haiku > transcript.jsonl
```

```bash
python scripts/render_mcp_demo.py transcript.jsonl
```

## Demo recording checklist

1. `make images` and confirm `make test-docker` passes.
2. Add the server to Claude Code (command above); start `claude` in an empty directory.
3. Prompt: *"Use the patchloop tools. Run the tests, find why median() is wrong for even-length lists, fix it
   with str_replace, run the tests again and show me the diff."*
4. Record: the failing `run_tests`, the `search`/`view_file` calls, the `str_replace`, the passing tests, `diff`.
5. Bonus shot: ask it to edit `tests/test_stats.py` and show the "Read-only file system" error.
6. Exit; run `docker ps --filter label=patchloop=1` to show the container is gone.
