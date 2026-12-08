# AGENTS.md — amplifier-bundle-context-intelligence

Guidance for AI agents and developers working in **this** bundle repository.

## Mode-reference checks: fix the checker, never waive an ERROR

Use Foundation `validate-bundle-repo` v3.16.1 or later. Earlier validators can
mistake glob/template storage paths ending in `*/context-intelligence` or
`{id}/context-intelligence` for an invocation of the internal mode. The fix
belongs in Foundation's mode-reference matcher, not this bundle's storage
paths or mode visibility.

Keep `modes/context-intelligence.md` at `advertised: false`. Do not delete valid
path references, advertise the internal mode, or treat the resulting ERROR as
a PASS. Select the corrected recipe with `CI_VALIDATE_RECIPE` and rerun the
full validator. Real mode-command references remain errors.

## Running the bundle validator in FULL mode

The validator runs its Python checks through a bash `python3` heredoc. In a default Amplifier
environment that `python3` lacks `amplifier_foundation` / `hatchling`, so the recipe self-downgrades
to `validation_mode: structural_only` — skipping BundleRegistry resolution of the layered includes
and the package build checks. To run **full** validation:

```bash
scripts/validate-full.sh           # validates this repo
scripts/validate-full.sh <path>    # or another bundle repo
```

It creates a private throwaway `uv` venv with `pip`, `hatchling`, `pyyaml`, a
latest compatible public Core wheel and canonical `amplifier-app-cli@main`.
Foundation follows canonical `main` through `uv pip --overrides`; it is not
supplied as a second direct requirement. `--upgrade` refreshes cached resolution
for each new runtime. The script emits `CI_VALIDATE_RUNTIME` with actual package
versions and resolved Git revisions; retain that output with the validation
results. Core uses the published-wheel channel, not Git main. The script then
invokes that venv's `amplifier` executable explicitly.
PATH alone is insufficient because the CLI supplies its own interpreter to recipe
shell steps. It preserves the caller's Amplifier settings identity, including
`AMPLIFIER_HOME` when set.

The default location is a unique, removed-on-exit directory under `TMPDIR` (or
`/tmp`), outside the validation target. Keep `TMPDIR` and any explicit
`CI_VALIDATE_VENV` outside that target: installed dependency skills would otherwise
be scanned as repository source. Set `CI_VALIDATE_VENV` only to a **new** path; an
existing path is refused rather than modified, and a newly claimed explicit path is
also removed on exit. Recipe selection is explicit: one cached Foundation validator
is selected automatically; zero or multiple matches stop before target normalization,
environment creation, or installation. Set `CI_VALIDATE_RECIPE` to a readable recipe
file to choose deliberately, including outside the default `~/.amplifier/cache/`
location. The selected path is printed; this choice does not update settings or caches.

The wrapper sets `enhance_diagrams: "false"`: diagram validation and deterministic
generation still run, but optional LLM label rewriting does not. Regenerate and
commit stale `bundle.dot` / `bundle.png`; do not suppress the freshness finding.

The wrapper is a launch/dependency helper, not the full-validator verdict gate. It propagates the
`amplifier tool invoke` exit status unchanged; process exit `0` does **not** mean validation PASS.
User/CI must inspect `env_check.validation_mode`, `build_check.build_tested`,
`build_check.build_success`, and `quality_classification.quality_level` in the
recipe results, plus `final_report`. Full PASS requires full mode,
a successful tested build, and no ERROR findings; a report cannot override
machine findings. The recipe has no structured `overall_verdict` field.
Result parsing remains outside this launch helper. A stale
diagram or validator ERROR must be resolved and the full check rerun; neither
is waived by a successful wrapper exit.

## Testing & what "done" looks like

Run these before calling anything done:

```bash
uv run pytest          # in modules/tool-context-intelligence-query   (module suite)
uv run pytest tests/   # in the repo root                             (top-level suite; see note)
uv run ruff check --no-cache . && uv run ruff format --check --no-cache . && uv run pyright
uv run pyright          # ALSO in modules/<the module you changed>   (see note below)
scripts/validate-full.sh   # then inspect env_check, build_check, quality_classification, and final_report
```

**Scope the root suite to `tests/` — a bare `uv run pytest` at the root does NOT work.**
Every module under `modules/` is its own uv project with its own lockfile and its own
`tests/conftest.py`, so an unscoped root collection fails twice over: module dependencies
are absent from the root venv (`ModuleNotFoundError: pathspec`), and several
`tests/conftest.py` files collide on the same `tests.conftest` module name
(`ImportPathMismatchError`). That is the per-module project layout working as designed,
not a defect to fix — CI matches it, running `pytest tests/ --ignore=tests/dtu` at the
root plus one job per module. Run each module's suite from that module's own directory.

**Pass `--no-cache` to the ruff gates.** Ruff's cache can report a file as already
formatted when it is not, and the root `ruff format --check .` is a CI gate. Real
instance: two files edited in-session were reported clean by a cached local `ruff format
--check .` ("190 files already formatted"), were committed in that state, and CI's Lint
job then failed on the exact same command — a later `git stash`/`stash pop` invalidated
the cache and the same tree reported "2 files would be reformatted". A cached green
format check is not evidence; re-verify with `--no-cache`, or against a clean checkout
(`git archive <sha> | tar -x -C "$(mktemp -d)"`), before trusting it.

**Run `pyright` from the MODULE directory too, not only the repo root.** The root
invocation does not reproduce a module's own Pyright configuration, so module-local type
errors pass the root gate and surface later in review. Real instance: a helper missing a
`-> int` return annotation was inferred as `None` and its result rejected at the call
site — **2 errors** from `modules/hook-context-intelligence`, **0** from the repo root.

**Green unit tests are the FLOOR, not proof of done.** This bundle wires **skills, modes,
networking, tools, and auth** — capabilities whose real behaviour lives at **seams** (see
*Seam Awareness* below), where a passing mock can hide a real break. Real, recent proof: two
read-path bugs (a blob-envelope parse and a `ci-blob://` bare-key normalization) passed *every*
unit test and were caught only against a **live server**.

So **"done" for any change that touches a seam is not "units are green" — it is real,
captured end-to-end evidence that the bundle works in production order.** A seam is any edit at
the edges: skill / mode / tool / hook / config wiring, the client↔server boundary, networking,
or auth. For those changes, done **requires**:

- **A real end-to-end run — Digital Twin Universe (DTU) or an equivalent live run** — exercising
  the ACTUAL code path a user hits: real server, real network, real auth. Not an inbound mock of
  the boundary (which is *banned as a gate* until reconciled to real behaviour — see *Seam Awareness*).
- **Captured evidence:** the real request/response, the identity/provenance of what actually
  answered, and the **fail-loud** behaviour on a real failure (down / 5xx / timeout / bad auth).
- If you crossed a seam without real evidence, it is **NOT done** — reconcile the mock to the real
  thing first.

**Agent, skill, and mode edits ALWAYS require a DTU run + the evaluation harness — never ship them
on unit tests alone.** An agent's delegation, a skill's guidance, a mode's gating, and the
tool/networking/auth wiring behind them only prove out when *loaded and exercised in a real
environment*. This repo ships the harnesses for exactly that — use them, don't reinvent them:

- **DTU profiles** — `.amplifier/digital-twin-universe/profiles/` (e.g. `context-intelligence-bundle-smoke-test.yaml`,
  `context-intelligence-redesigned-mode-validation.yaml`, `context-intelligence-contributes-migration-validation.yaml`,
  `context-intelligence-mode-activation-validation.yaml`, `context-intelligence-signals-validation.yaml`,
  `context-intelligence-upload-format-validation.yaml`). Launch the
  change in a DTU and drive the real agent/skill/mode/tool path end-to-end.
- **DTU backends are provisioned non-compose**: Neo4j Community 5.26.22 LTS via
  `docker run` (APOC Core bundled, GDS omitted) + the standalone
  `context-intelligence-server` over `bolt://localhost:7687` (`WEB_CONCURRENCY=1`).
  The server repo's docker-compose path is retired as a DTU dependency — every
  server-backed profile launches `context-intelligence-backend.yaml` first and
  points at its forwarded port. See that profile's header comment for the recipe.
- **Evaluation methodology** — the `context-intelligence-eval-design` and
  `context-intelligence-evaluation-methodology` skills. Design/run the evaluation scenarios that
  score the behaviour, and capture the results as the evidence of working order.

Match the gate to the change: pure-internal logic → units + `validate-full.sh`; **a seam crossing —
including ANY agent / skill / mode / tool / networking / auth edit → units + `validate-full.sh` + a
real DTU run + the evaluation harness, with captured evidence.** Skipping the live run on a seam
change is how a green build ships a broken bundle.

## Scheduling defects: what a green unit suite structurally cannot see

A worked example, from the self-healing replay work (#403), of *why* the seam gate above is
not bureaucracy. Three defects shipped past a fully green 740-test suite and were each
caught only by a real DTU run against a real, slow destination:

1. **The background task never ran.** Scheduled inside a session it delivered **zero**
   events, because `cleanup()` cancelled it before its first several-hundred-millisecond
   request completed. The code was correct; it simply never got wall-clock.
2. **Cancellation discarded completed work.** Progress was persisted only after a whole
   batch finished, so teardown threw away every delivery already made.
3. **The fix for (1) taxed every exit.** It waited on a task that never completes (an
   infinite loop), turning a 2-second *ceiling* into a flat 2-second *cost* on every
   session exit, including the common case with no work to do.

All three are one shape: **work performed but not recorded, or a wait bounded on the wrong
thing.** Unit tests do not cancel tasks mid-flight, do not measure teardown wall-clock, and
do not run against a destination slow enough for the race to exist. So when a change adds
background work, a timeout, a grace period, or anything cancelled at shutdown, treat
"scheduling" as its own seam:

- **Measure the teardown cost in both states** — with work in flight and with none. A
  budget that is always spent is not a budget.
- **Assert that cancellation preserves progress**, not merely that it terminates.
- **Be precise about what you are waiting for.** "Wait for the work to finish" and "wait
  for the worker to finish" read identically and diverge the moment the worker is a loop.

A fourth defect in the same work was a *test* defect of this family: a duplicate-detection
check counted workspace-wide nodes while itself creating new sessions, producing a
confident false FAIL on a system behaving perfectly. **Scope a uniqueness assertion to the
entity actually replayed**, never to a shared namespace the test is concurrently writing to.

## Authoring data-query & navigation skills — evidence-based, against a live graph

The data-query and navigation skills (`context-intelligence-graph-query`, `-derived-metrics`,
`-gds`, `-session-navigation`, `-session-reconstruction`, and any skill that ships Cypher or
graph/file navigation steps) encode queries whose **correctness only exists relative to REAL
data**. A query that *parses* is not a query that is *correct* — it can 500 on a type it didn't
expect, silently over-count by reading echoed events, or read a corrupted/renamed property and
return a confident wrong number. None of that is visible without running it against real data.

So authoring these skills is **evidence-based, live-first — never from memory or the schema doc**:

- **Validate every query/step against a LIVE graph (or real files) as you author it**, not only
  at the "done" gate. Run it against a real server's `/cypher` (a DTU-backed server for isolation)
  — or, for file-navigation skills, against real session `events.jsonl` — on real data.
- **Cross-check the result against ground truth**, not just "it ran": a second independent
  computation (e.g. aggregate vs an independent reduce), a hand-verified subset, and a **negative
  control** that proves the discipline is load-bearing (e.g. the bare `sum()` that returns HTTP
  500 without `toFloat()`). "Returned 200" is not evidence of correctness.
- **Work in an evaluation loop:** author → run against live data → check vs ground truth → correct
  → re-run, until the query is proven. For skills whose value is a *behaviour* (an agent following
  the guidance), score the behaviour with the evaluation harness (`context-intelligence-eval-design`
  / `-evaluation-methodology`) on a DTU — not the query in isolation.
- **Never author without validating the skill's impact on ACTUAL behaviour.** A guidance or query
  edit that has not been shown to change what runs — *correctly* — is **not done**. Capture the
  before/after: the wrong query over-counts / 500s; the shipped one returns the verified figure.

Validate pagination against stored property and serialized cursor types: native
zoned datetimes need `datetime($after_started_at)` in both cursor comparisons,
with a unique-ID tie-break and scoped oracles. Timeout evidence must name the
source and effective `error.request_timeout`; a client timeout neither proves
server-down nor cancels prior database work.

The bar, from this repo's own history: the cost/token aggregation patterns were proven three ways
(aggregate == independent reduce == hand-summed subset) on a live graph, **and** re-run on a DTU
with a negative control, **before** a single line was written into the skill. Ship queries you have
watched return the right answer on real data — nothing less.

## Transcript reader bounds

Character budgets do not bound empty text blocks or message-free records. Keep
independent aggregate retained-part and consumed-physical-line limits in the shared
native/persisted reader. Admit each line's message, issues, omissions and cursor
atomically; a deferred/lookahead line owns no effects on the current page. Test
blank-line cursor progress, exact-boundary EOF and message-free continuation pages.
Guard the iterator against a second lookahead and test aggregate exact-fit parts;
ordinary native bounds must remain testable without configured secure-open support.

## Architecture note

This bundle ships **layered, composable behaviours** — `context-intelligence-navigation` ⊂
`-analysis` ⊂ `-design`, plus an orthogonal `-logging` (the telemetry hook only) and the umbrella
`context-intelligence`. The telemetry hook is **pure telemetry** (it does not load skills). The
`context-intelligence-graph-query` skill is **vendored statically** at
`skills/context-intelligence-graph-query/SKILL.md` (sourced from the server repo's `main`) and
carries its own leading no-server guidance block — there is **no runtime skill fetching, syncing,
or configuration knob**. See the README.

Navigation and standalone transcript share the capture-independent `context-intelligence-transcript-read`
behavior. Keep root navigation's delegate, skills and transcript tools; shared ownership does not
reduce effective tool count or runtime schema cost. Standalone owns logging; navigation must not add it.

Destructive retention uses `config.strict_global_recovery_state_root()`, not the
forgiving settings readers. `prune.recovery.recovery_guard()` combines that
authority with standard CLI state and explicit roots; `prune.operations.prune_file()`
owns the mandatory guards for every caller. See the README's pruning and scheduling
sections for the refusal and installed-policy contracts.
Treat metadata as legacy-absent only on `lstat()` `FileNotFoundError`, never following `exists()`.
Refuse metadata symlinks, including dangling links, before any prepared receipt or source mutation.
Treat dangling native-history links and transfer fences as present; use non-following presence checks.
Preserve history type/stamp validation and both transfer-fence checks before pruning or writing a receipt.
Prove watch retries with `run(refresh=False)` after real capture-lock release, including stale pending cleanup; refresh-only success is not sufficient.
Validate administrative CLI options by presence (`is not None`), not truthiness.
Reject invalid combinations before constructing runners, creating state, or making network requests.
Before trusting absent nonretired recovery membership, validate cursor-to-artifact
references and canonical lowercase source IDs read-only. Keep this semantic check
separate from schema-only retirement: explicit abandonment must not repair outcomes.
Keep JSON/status refusals local to each capture. A parser failure must not erase
validated snapshot facts, acknowledged offsets, or permanent `source-changed` quarantine.

Matching numeric versions do not prove shared-library API compatibility.
Verify installed CLIs against their declared sources, without `PYTHONPATH`.
Distinguish editable checkout project resolution from non-editable wheels and
standalone installs, whose production requirements still select Git `@main`.
Before merge, pin candidate CLIs and their shared library to the same revision;
recovery also needs the matching hook. See each CLI's installation guidance.

## Seam Awareness

This bundle has **seams** — integration boundaries where one module's wiring touches the rest of
the bundle (kernel lifecycle, config resolution, the skill↔server bridge, the served-skill↔loader
delivery path). These seams have **regressed before** (e.g. issue #283), so treat any change to
tool / skill / config wiring as crossing one.

Two rules govern how you treat a seam:

- **Know PERSIST vs ELIMINATED.** A **PERSIST** seam is part of the bundle's real function — you
  must **cross it and test the real crossing** (not a stand-in). An **ELIMINATED** seam existed
  only because of removed machinery (the old `skill_sync`) — it must **stay gone**; its removal was
  proven **once** at cutover, and the standing guard against reintroduction is the residue grep,
  **not** a permanent test asserting a deleted feature stays deleted (that is testing a ghost).
- **Never trust a mock on a seam until it's reconciled to the real thing.** A double that records
  what our code *calls* (outbound spy) is fine. A double that *fabricates the boundary's response*
  (inbound fake — e.g. a mock server returning canned rows) is **not a gate** until it has been
  compared against real behaviour and kept in sync. An unreconciled mock sitting on the very
  boundary it claims to verify is banned.
