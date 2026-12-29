# Experiments

Written before the runs. Changes after a run starts are added below as dated amendments, never edited in.

## X1: does the toolset effect hold? (Phase 4)

**Question.** E1 and E2 found that the structured tools solve more tasks than bash alone (12 vs 3 of 36, one trial,
one model; ADR-012). Does that hold with three trials per task, and with a second model from another family?

**Arms.** For each model: `structured` (the six tools) and `bash_only` (bash and submit). Same 36 tasks, same
prompts, same budget for both arms.

**Models.** M1 is `qwen3:8b` with 16K context and thinking off, as in E1 and E2. M2 is a second model from another
family that supports tool calls and fits on the runner with the sandbox: _to be chosen, see "Open decisions"_.

**Trials.** 3 per task and arm: 36 x 2 x 3 = 216 episodes per model. Finished episodes are skipped on a rerun.
The first trial of M1 runs alone first, and its result is reported before trials 2 and 3 start.

**Main metric.** Solve rate per task, averaged over its trials. The effect is the mean over tasks of
(structured - bash_only).

**Test.** Tasks are paired. The 95% interval comes from 10,000 resamples of tasks with replacement
(`patchloop.evals.paired`). A sign test on the tasks where one arm did better is reported next to it. 216
episodes are not treated as 216 independent samples. Every result is given on all 36 tasks and on the 31 held-out
tasks, without the 5 development tasks of ADR-012.

**Budget.** 40 steps per episode, as before. The time limit per episode is set from the pilot below, high enough
that the step limit, not the clock, ends almost every episode, and is the same for both arms. The number of
episodes that hit the time limit is reported. Infrastructure errors are not attempts: they are listed, rerun, and
never scored as failures.

**Where.** GitHub Actions `ubuntu-latest` (4 CPUs, 16 GB), Ollama on the CPU in its official Docker image, the
model file cached between jobs. A manually started workflow (`.github/workflows/experiment.yml`) splits the tasks
into shards, runs both arms in each job, uploads results even when a job fails, and merges them in a last job.
Every result records the runner, CPU, model digest, Ollama version and commit. The results come into the repo in
a pull request, never by a push from the workflow. These runs replace E1 and E2 as the comparison and are not
mixed with the laptop results.

**Pilot.** 2 tasks x 2 arms x 1 trial on M1. Report tokens per second, minutes per episode and the projected total
before anything longer runs. Result: _not measured yet_.

**What would change the conclusion.** An interval for M1 that includes 0 means E1/E2's effect did not replicate.
If the effect shrinks or flips for M2, that is the headline and is reported first.

## Open decisions

- M2: candidates are `llama3.1:8b` (Meta) and `granite3.3:8b` (IBM). Both are about 5 GB, support tool calls in
  Ollama, and are from different families than Qwen.
- A free API model (Gemini on a project with no billing account): needs your real limits from the provider's
  console before any request is sent.

## Amendment 2026-12-29: pilot result and the settings it fixes

Pilot: run [52495688698](https://github.com/varad-oss/patchloop/actions/runs/52495688698), commit `78bb739`,
`qwen3:8b` (digest `500a1f067a9f`), Ollama 0.40.26, Intel Xeon 6975P-C x 4, 15 GB. Tasks
`toolz__keyfilter-negate_condition-009` and `toolz__cons-swap_args-010`, both toolsets, 1 trial
(`results/X1-pilot-qwen3-*`). These 4 episodes are development data and are not part of any reported result.

| | value |
| --- | --- |
| minutes per episode, mean / max | 32.2 / 68.5 |
| seconds per step | 87 |
| output tokens per second of wall time (prefill, tests and tools included) | 0.60 |
| episodes that hit the 7,200 s limit | 0 of 4 |

Projected: one trial of one model is 72 episodes, about 39 runner-hours. With one task per job (36 jobs, 20 at
once) that is about 2 to 4 hours of wall time. All of X1 (2 models x 3 trials) is about 230 runner-hours, roughly
12 to 20 hours of wall time. Four episodes are a small sample, so these are rough.

Fixed from this: 7,200 s per episode for both toolsets (the slowest pilot episode used 4,113 s; at the slowest
pilot pace a full 40 steps take about 5,100 s), and one task per job, so a job (two episodes) stays well under
GitHub's 6-hour limit.
