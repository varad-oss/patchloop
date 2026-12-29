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

## Amendment 2026-12-29: the stronger-model arm, Gemini's free tier

Written before any Gemini request. The key belongs to a Google project with no billing account, so requests past
the free quota are refused, never charged. Only the public benchmark code is sent; free-tier data may be used by
Google, which is acceptable for public code.

- **Model.** Chosen by a fixed rule before seeing results: the newest stable `gemini-<version>-flash` (not lite,
  not preview) that the key can call. Flash, not Pro, because the free tier gives Flash many more requests a day.
  The list the key can call and the choice are saved with the results (`gemini-models.txt`).
- **Same as M1.** Same 36 tasks, prompts, tools, 40 steps and 12,000-token compaction threshold, so only the model
  changes. Thinking effort `low`. 1,800 s per episode for both toolsets.
- **Limits.** One job, one episode at a time. A client-side limiter spaces requests (10 a minute to start) and
  backs off on a per-minute 429. A daily-quota 429 stops the run cleanly: the unfinished episode is discarded,
  not scored, and the run continues after midnight Pacific. Google does not publish the free limits for Flash, so
  the pilot measures how far one day's quota goes.
- **Pilot.** 3 tasks x 2 toolsets x 1 trial: `toolz__keyfilter-negate_condition-009`, `toolz__cons-swap_args-010`,
  `boltons__floor-negate_condition-003`. Development data, not reported. It gives requests per episode, the
  day's quota, and so the number of days per trial. Result: _not measured yet_.
- **Trials.** 1 trial of both toolsets first. More only if the quota allows them in a reasonable number of days.

## Amendment 2026-12-29: Gemini model changed to Flash-Lite, before any reported run

- The rule above chose `gemini-3.8-flash`. Its free quota on this project ended after 19 requests
  (run 52514373874), about 20 a day, so one trial (about 1,700 requests) would take over 80 days. Those
  episodes also failed on a bug, fixed since (thought signatures, PR #3). None of them is reported.
- `gemini-3.5-flash-lite` works: a 3-task pilot (run 52520512684, development data) solved 6 of 6 episodes,
  with 23 requests and 1 to 4 minutes per episode, and 183 requests in the day without reaching the quota.
- So the stronger-model arm is `gemini-3.5-flash-lite`, thinking effort `low`, everything else as above. Trial 1
  runs until the daily quota stops it and continues after midnight Pacific. The quota itself is measured by that
  stop and recorded here. `gemma-4-31b-it` is probed separately (thinking must be off) and is not part of X1.
