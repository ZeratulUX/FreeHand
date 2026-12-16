# FreeHand Lab · efficiency experiment

Local experiment based on FreeHand 0.1.5, commit `50ffa8842478ff61982d1b2b543fe8486412566c` (MIT).
The root `AGENTS.md` is the upstream development guide. [`lab/AGENTS.md`](AGENTS.md) is the optional **global**
instructions file for an isolated Lab profile; it is not a replacement for the root guide or the engine policy.

## Isolated profile and server

From this checkout (adapt `uv` to your local executable):

```sh
uv sync --extra dev --locked
umask 077
mkdir -p .venv/lab-profile
export FREEHAND_HOME="$PWD/.venv/lab-profile"
export FREEHAND_LAB=1
cp -n lab/AGENTS.md "$FREEHAND_HOME/AGENTS.md"
.venv/bin/freehand web --port 0 --no-open
```

Use the loopback address printed there. Do not copy any credentials, history, settings, daemon state or skills from
an active profile. To test without model use, point `api_base` at a loopback fake with `auth: "none"`. The CLI
refuses Lab mode if `FREEHAND_HOME` is unset or resolves under the standard `~/.freehand`. `FREEHAND_LAB=1` opts
new CLI/web sessions in; alternatively use `"lab_efficiency": true` in an isolated profile/session config.
`"tool_output_max_chars": 8000` is the default Lab output-content budget; the omission marker and exit/timeout
footer are additional. The entire original log is retained. A third identical command/output/exit combination
warns (locally and in context), but never blocks a command or deduplicates a test execution.

On Apple Silicon, install dependencies with `npm ci` in `desktop/`, make `uv` available on `PATH`, then run
`npm run app:lab`. The ad-hoc development build is
`desktop/dist/mac-arm64/FreeHand-Lab.app`, bundle ID `local.freehand.lab`. Do not move it over an installed app.
Lab Electron uses its own macOS `FreeHand-Lab` application-data directory, starts only the checkout/bundled CLI,
and disables release updates. For a test launch, set `FREEHAND_LAB_PROFILE` to a new absolute directory inside
`.venv/`; Electron uses `<profile>/harness` as `FREEHAND_HOME` regardless of any inherited setting. Build and UI
smoke checks do not need any model credentials. For smoke only, `FREEHAND_DESKTOP_SMOKE=1` loads the actual window,
prints a readiness report and exits (the isolated daemon can be left to idle, e.g. `FREEHAND_WEB_IDLE_S=15`).

## Budgets and recovery

- A session is one task; follow-ups, retries, rewind, resume and conversation forks do not reset its budget.
  Start a blank session for a genuinely different task. Auto picks 15, 30 or 50 from the first task's word/step
  count without sending a classification request. These are targets; Auto escalates as needed to the absolute
  ceiling of 60. Manual selects 15, 30, 50 or 60 as an enforced cap. A manual stop can resume with a higher cap
  without resetting the ledger; 60 cannot be increased.
- A call is charged at the local provider dispatch boundary, including failed attempts, provider resends,
  compaction, titles and suggestions. Optional calls are paused near the target to leave five calls for review
  and tests. The Lab queues steering into later requests instead of using implicit server-side continuations.
  Shell children running this Lab runtime can share the inherited `FREEHAND_LAB_TASK` ledger; external agents,
  commands that discard that inheritance, and provider/SDK-internal retries are not observable. A failed or
  interrupted send still consumes its local attempt; token counts use only usage actually reported.
- The GUI shows cumulative calls, remaining headroom, new/cached input and output tokens, and two separate review
  statuses entered by the person. It does not certify review, assess test coverage or estimate any Plus quota.
  New input means reported input minus cached reads; cache writes, when included in input, are part of new input.
- A reserve warning writes `.state/lab-checkpoint.json`; the global reserve retains
  `.state/lab-checkpoint-55.json` separately. At a budget stop, read the latest checkpoint, linked transcript,
  journal and original tool logs. Recover decisions and test evidence from these artifacts; a stopped run is
  not complete. The worktree remains on disk. Shell children or forks can have their own checkpoint files, tied
  to the shared task ledger. For headless CLI automation, `stopped_lab_budget` exits nonzero.
- Context is left append-only in ordinary requests, without per-call telemetry in the experimental prompt.
  Adaptive compaction uses reported context when available, an estimate otherwise, and the configured model
  window and recent-history cap. It keeps initial instructions/task and the native recent tail, stores the full
  prior transcript in `log/outputs/`, and asks the summary to retain decisions, error/test evidence and next steps.
  A failed or nonshrinking summary does not replace history. Responses keeps the main session's existing cache key
  across calls and restart; compaction gets a stable separate key. Rewriting the middle on compaction can still
  invalidate that part of a provider cache. No provider cache hit or savings percentage is guaranteed.

## A/B protocol (documented, not executed)

1. Keep A at the pinned baseline and B at the candidate commit. Use independent clean copies of the same fixture
   revision; assign each run a blank `FREEHAND_HOME`, one browser profile and an ephemeral loopback port. Match
   platform, exact deployment/account, Sol 6.2 Medium if available, output/context limits and identical task text,
   global instructions and evaluation criteria. Turn optional titles/suggestions off in both for the primary
   comparison; run a separate matched comparison if measuring their effect. Use a scripted loopback fake first
   to verify instrumentation. Obtain approval separately before sending any task to a real provider.
2. Preselect small/medium/complex tasks and their required tests, expected outputs, reviewer rubric and an allowed
   max of 60 observable attempts for both. Use a neutral observer/checkpoint procedure for A rather than editing
   its prompts. Randomize A/B order per fixture, use fresh sessions, and record cold first requests and warm
   within-session calls separately. Never reuse real credentials or histories between profiles; if approved for
   live runs, provision access separately. Keep failed, interrupted and budget-stopped runs in the denominator.
3. Reconcile A's local request traces and usage journal with B's ledger plus traces/journal. Record attempted
   calls by purpose, failed requests and missing usage separately. Sum provider-reported new input, cached input,
   output and gross tokens (input + output), by task and paired arm. Report elapsed time, log clipping, test pass
   counts, Standards and Spec findings, completion and checkpoint recovery. Record provider options/cache behavior
   and distinguish reported usage from billing. Export aggregates only, not prompts, tokens of access or traces.
4. Report paired deltas and the sample size, including regression cases. Check correctness and coverage before
   interpreting a reduction as a win. No live benchmark or target percentage is part of this experiment delivery.
