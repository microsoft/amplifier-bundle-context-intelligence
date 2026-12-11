# amplifier-bundle-context-intelligence

An [Amplifier](https://github.com/microsoft/amplifier) bundle that captures session events as structured data for analysis and querying.

By default, the recording hook writes eligible session events to a local JSONL log and sends them to every configured [Context Intelligence Server](https://github.com/microsoft/amplifier-context-intelligence) whose include/exclude rules match the session's working directory. To pause both kinds of recording without removing destinations, [disable the hook](#recording-hook-switch).

---

## What it does

| When recording is enabled | With configured destinations (read access does not require recording) |
|---------------|------------------------------------------------|
| Writes `events.jsonl` + `metadata.json` per session, both tagged with `workspace` | Fans each session's events out to every destination whose include/exclude patterns match the session's working directory |
| | Enables graph-powered Cypher queries via `graph_query` tool |
| | Enables `blob_read` tool for resolving `ci-blob://` URIs |

Two agents are included for querying session data:

- **`graph-analyst`** — primary entry point. Queries the context-intelligence property graph using Cypher, resolves `ci-blob://` URIs, and automatically delegates to `session-navigator` when the graph server is unreachable or returns 0 sessions.
- **`session-navigator`** — local fallback agent. Navigates session data via flat JSONL files using safe `bash`/`jq`/`grep` extraction patterns when the server is unavailable. Invoked only by `graph-analyst` via the delegation chain — external callers should use `graph-analyst` as the entry point.

### Transcript recall

The `context-intelligence-navigation` behavior and the standalone
`context-intelligence-transcript` behavior mount a user-invocable `/transcript` skill
and the `session_transcript` tool. With no arguments, `/transcript` replays the current
session's native user/assistant capture. Use `/transcript abcdef12` for a unique
short ID (at least eight characters), or `/transcript FULL-ID` for an exact ID.
Pass an intent to use the current transcript as source material, or pass
`--session ID[,ID...]` to target multiple captures. Prefixes are resolved across
the mounted hook's local capture store; ambiguous matches name the character
position where the candidates diverge and ask for at least that many, never
guess. Exact IDs take precedence, including over the derived `<id>_<agent>`
sub-agent captures that every session ID prefixes: a session whose capture is
still initialising is reported, never answered with one of its own sub-agents.
Use the returned full ID when paging.
Embedding hosts with a custom capture resolver own resolution in their storage.
The shared library exports `resolve_session_id(reference, candidates)` so hosts
and other tools can reuse the same exact-first, unique-prefix lookup without
reading transcripts or contacting a graph server. The reader
preserves stored message strings, paginates only between messages, and does not call the
graph or parse provider-raw payloads. Other hosts can provide their own capture resolver;
the reusable library itself takes explicit event and metadata paths. Stored captures are
replayed verbatim and can contain sensitive content; the logging hook's JSON sanitization
is not redaction.

Trusted hosts can opt in to reading an exact native capture outside the normal
store with transcript-module mount config:

```yaml
capture_roots:
  review_copy:
    directory: /srv/captures/review-copy
    session_id: example-session-full-id
```

The directory must contain literal `metadata.json` and `events.jsonl` files.
For a Foundation-persisted conversation directory, explicitly add
`capture_format: amplifier-transcript` to that trusted entry instead. That profile
reads only `metadata.json` and `transcript.jsonl`; it does not probe events or
backups. Omitted `capture_format` remains strict native `context-intelligence`
with schema `1.0.0`. There is no format detection or fallback.

This is a restricted local read grant, not a tool-supplied path or a change to
hook storage. It is disabled by default. Call `session_transcript` with
`{"capture_root":"review_copy","max_messages":1}`. Keep `capture_root` and the
returned `next_after_event_line` as `after_event_line` on every follow-up; do
not switch to `session_ids`. Each page includes the configured alias and canonical
directory in `source`. Aliases match `^[A-Za-z][A-Za-z0-9_-]{0,63}$`;
`session_ids` and `after_event_lines` cannot accompany an alias, even when empty.

Configured reads require descriptor-relative no-follow operations (currently
supported POSIX platforms). Unsupported platforms fail closed for this opt-in
route; ordinary session resolution is unchanged. Symlinks, including directory
ancestors, and nonregular capture files are refused. Directory identity is pinned
at mount, and metadata must match the configured full session ID before events
are opened. This does not make writable capture contents immutable. See the
[transcript module contract](modules/tool-context-intelligence-transcript/README.md)
for errors and pagination. Captures remain verbatim, not redacted: configuring an
alias does not make their contents safe to share.

The persisted profile projects only stored user/assistant text. String content
is unchanged; ordered text blocks retain exact strings and original indices in
JSON, with block boundaries labeled in text output. It omits tool/system/developer
messages and known nontext blocks, reports omission counts, and marks unknown or
malformed records `partial`. Stored reminder text is preserved with boolean
context flags when present; stored roles do not prove human authorship. Missing
timestamps, workspace and schema are `null`, not fabricated. Persisted pages add
`source_format: amplifier-transcript`, `source_file: transcript.jsonl`, and
`cursor_unit: physical_line` to `source`. Keep the alias when paging: the existing
`event_line`/`after_event_line` names refer to physical lines of the selected file.
This is a bounded text projection, not the CLI's display policy or a new persisted
schema. It neither reconstructs provider continuation state nor certifies a full
structured message.

Every transcript page independently caps retained typed text blocks at **1,000**
and consumed physical lines at **1,000**, alongside the existing message and
content-character budgets. Empty text blocks count toward the block limit, not
the character budget; strings retain their existing accounting. A whole message
over the block limit fails with `message_too_many_parts`; otherwise it is deferred
whole if only the remaining page budget is insufficient. The shared line limit
also applies to ordinary/configured native reads and counts blank, ignored,
omitted and malformed lines after the incoming cursor. A page can contain no
messages and still have `has_more: true`: continue with its returned cursor.
Only actual capture issues make a page `partial`, not a filled budget.
The compatible text marker `MORE MESSAGES AVAILABLE` means unread physical
input remains, not necessarily another eligible user/assistant message.

For scripts outside an active Amplifier session, pass one or more capture directories:

```bash
python scripts/context-intelligence.py transcript \
  --session-dir /host-specific/captures/SESSION/context-intelligence \
  --max-messages 50 --format text
```

A **`/context-intelligence` mode** is also included for building new context intelligence-aware tooling. Activate it to enter a design workspace where you can investigate session data, explore the graph model, and produce reusable Amplifier components (skills, agents, context files, recipes, CLIs) for your project.

### Composition — pick the layer you need

The bundle ships as **composable layered behaviors** rather than one monolith. Richer layers `include` the lighter ones, so you compose only what you need:

| Behavior | Adds | Use when |
|----------|------|----------|
| `context-intelligence-logging` | the telemetry hook only (event capture + optional server fan-out) | you want **pure session telemetry/logging** — no agents, tools, skills, or mode |
| `context-intelligence-navigation` (Layer 1) | `session-navigator`, `session_transcript`, and `/transcript` (no graph server) | native transcript recall and local/offline navigation |
| `context-intelligence-analysis` (Layer 2) | `graph-analyst` + graph/query skills + the query tools (⊃ navigation) | graph read/query/exploration, no design mode |
| `context-intelligence-design` (Layer 3) | the `/context-intelligence` design mode (⊃ analysis) | full read/query **plus** the tooling-design workflow |
| `context-intelligence` (umbrella) | `design` **+** `logging` together | the full drop-in: read/query/design **and** session instrumentation |

The umbrella `context-intelligence.yaml` is the drop-in install (Quick Start below). Reach for a single layer when an integrator needs something leaner — e.g. compose `context-intelligence-logging` into an app that only needs telemetry, with zero analysis/skill machinery.

---

## Understanding workspace

**Workspace** is the primary organizing label for event data. It is written into every local file and every server POST, and it is how you scope a query to one project's sessions. Typical uses: separate projects (`my-api`, `frontend`), separate environments (`dev`, `staging`, `prod`), or separate teams on a shared server.

> **Workspace is not a security boundary.** It is a label the *client* chooses, not an access control. The server does not bind a credential to a workspace, does not validate the `workspace` a client sends, and `graph_query` accepts `workspace: "*"` to read across all of them — as does hand-written Cypher that simply omits the filter. On a shared server, every credential can read every workspace: separation is by convention, not enforcement. If you need one contributor to be unable to read another's data, that has to be enforced at the server or network layer — see [remote-access-sharing.md](https://github.com/microsoft/amplifier-context-intelligence/blob/main/docs/remote-access-sharing.md) in the server repo.

### How workspace appears in data

`workspace` is a top-level field in all three places data is written:

**`events.jsonl`** — every line:
```json
{"event":"session:start","workspace":"my-project","timestamp":"2026-01-15T10:23:44.123Z","data":{"session_id":"abc-123","working_dir":"/home/user/myapp",...}}
```

**`metadata.json`** — session-level record:
```json
{"format":"context-intelligence","version":"1.0.0","session_id":"abc-123","workspace":"my-project","parent_id":"","started_at":"2026-01-15T10:23:44.123Z","last_event_at":"2026-01-15T10:23:59.789Z","status":"completed","ended_at":"2026-01-15T10:24:01.456Z","working_dir":"/home/user/myapp"}
```

**Server POST** (`POST /events`) — forwarded to the CI server:
```json
{"event":"session:start","workspace":"my-project","idempotency_key":"aci-event-v1:<sha256>","data":{...}}
```

### Resolution priority

The hook resolves `workspace` using the same `config → coordinator → default` pattern as all other properties:

| Priority | Source | Notes |
|----------|--------|-------|
| **1 (highest)** | `config["workspace"]` | From `settings.yaml` or env var — see [Configuration reference](#configuration-reference) |
| **2** | `coordinator.config["workspace"]` | Set programmatically before the session starts — see [Embedding](#embedding-in-an-amplifier-application) |
| **3 (lowest)** | `project_slug` derived from working directory | Automatic — `/home/user/my-api` becomes `-home-user-my-api` |

---

## Quick Start

### 1. Install

**Add to an existing app** (recommended) — layers the behavior on top of your active bundle without pulling in foundation as a dependency:

```bash
amplifier bundle add git+https://github.com/microsoft/amplifier-bundle-context-intelligence@main#subdirectory=behaviors/context-intelligence.yaml --app
```

**Standalone** — creates a dedicated session configuration using the full root bundle (includes foundation). This flow intentionally omits `--app`: `bundle use` selects a dedicated standalone configuration rather than layering the bundle onto the active app config (which is what `--app` does for the recommended install above).

```bash
amplifier bundle add git+https://github.com/microsoft/amplifier-bundle-context-intelligence@main
amplifier bundle use context-intelligence
```

Every Amplifier session will now write events to local JSONL files automatically — no server required.

### 2. (Optional) Forward events to one or more servers

To push events to the [Context Intelligence Server](https://github.com/microsoft/amplifier-context-intelligence) for graph storage and querying, you need a running server instance and its API key. See the [server repository](https://github.com/microsoft/amplifier-context-intelligence) for setup instructions.

Forwarding is configured with **`destinations`** — a named map of servers, each routed by `.gitignore`-style patterns on the session's working directory. Put the secret in `~/.amplifier/keys.env` (loaded automatically, never committed) and reference it from `~/.amplifier/settings.yaml`:

```bash
# ~/.amplifier/keys.env  — secrets only, never commit
MAIN_CI_KEY=<your-api-key>
```

```yaml
# ~/.amplifier/settings.yaml
overrides:
  hook-context-intelligence:
    config:
      destinations:
        main:
          url: "http://localhost:8000"
          api_key: "${MAIN_CI_KEY}"      # resolved from keys.env before it reaches the hook
          include: ["**"]                # every session (the default)
```

That single-destination block is the common case. To route different projects to different servers — or to exclude some entirely — add more named destinations; for the full routing model and pattern rules, see [Server forwarding — `destinations`](#server-forwarding--destinations) in the Configuration reference.

> **Never write a literal API key into `settings.yaml`.** That file is version-controllable configuration; a secret written there is one accidental commit away from exposure. Always reference it via `${VAR}` from `keys.env`.

### 3. Verify

After running a session:

```bash
ls ~/.amplifier/projects/<project_slug>/sessions/*/context-intelligence/
# events.jsonl  metadata.json

head -1 ~/.amplifier/projects/<project_slug>/sessions/*/context-intelligence/events.jsonl | jq .workspace
cat ~/.amplifier/projects/<project_slug>/sessions/*/context-intelligence/metadata.json | jq .workspace
```

If the server is configured, open `http://localhost:8000/dashboard` — your session will appear once authenticated.

---

## Exploration guide

If you're wondering what's worth trying after getting set up, [`docs/context-intelligence-exploration-guide.md`](docs/context-intelligence-exploration-guide.md) is a curated list of things to explore — verifying the connection, testing session capture, querying the graph, and more. Not a formal test plan; more "here's what's interesting."

---

## Troubleshooting

Forwarding warnings map to precise causes. See
[`docs/troubleshooting.md`](docs/troubleshooting.md) for the symptom → cause → fix guide
(degraded/retrying, `az login` token-unavailable, and the sustained-401 circuit breaker),
and [`docs/remote-server-troubleshooting.md`](docs/remote-server-troubleshooting.md) for
remote / Azure-deployed servers (APIM, Entra, tuning, the auth probe cookbook, and
recovering undelivered events). When a session runs **inside a DTU / Incus container** and
can't reach the server at all, see
[`docs/container-dns-troubleshooting.md`](docs/container-dns-troubleshooting.md) for the
container-networking layer (the `localhost`→gateway rewrite and the tailnet-name / MagicDNS
LAN floor).

---

## Configuring via the Amplifier app-cli

When this bundle is loaded through the [Amplifier app-cli](https://github.com/microsoft/amplifier-app-cli) (`amplifier bundle add`), the app-cli provides a `settings.yaml` override mechanism for passing configuration values that differ from the bundle's defaults — for example, a different server URL or workspace name, or when your organisation names secrets differently in `keys.env`.

### The override pattern

`~/.amplifier/settings.yaml` is the app-cli's knob for bundle configuration. It is safe to commit to version control **as long as secrets are referenced via `${VAR_NAME}` interpolation**, never as literal values. The actual secrets stay exclusively in `~/.amplifier/keys.env`. The `${...}` placeholder is resolved by the app-cli **before** the value reaches the hook — the hook reads only its mount config dict and never the environment directly, so the variable name in `keys.env` is entirely your choice (it never has to match any `AMPLIFIER_*` convention).

The actual `destinations` configuration — its sub-keys, routing rules, pattern semantics, defaults, validation, and per-project overrides — lives in one place: [Server forwarding — `destinations`](#server-forwarding--destinations) in the Configuration reference.

---

## Embedding in an Amplifier application

### Sending application events without mounting a hook

Install `amplifier-bundle-context-intelligence[client]` to use the public async
client. Applications can build a single-event envelope and submit it through the
same server/auth contract used by the bundle:

```python
import os
from datetime import datetime, timezone
from uuid import uuid4

from context_intelligence import AsyncCIClient
from context_intelligence import build_event_payload

payload = build_event_payload(
    event="application:diagnostic",
    workspace="my-project",
    data={
        "session_id": "application-session-123",  # stable across this session
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event_id": str(uuid4()),                # generated once per occurrence
        "phase": "completed",
    },
)
# Persist this exact envelope in your outbox before dispatching, if needed.
client = AsyncCIClient(os.environ["CI_SERVER_URL"], os.environ["CI_API_KEY"])
receipt = await client.ingest(payload)
```

`build_event_payload` is a pure, detached JSON transform. Its deterministic
`aci-event-v1` key matches the telemetry hook. The caller supplies event/session
identity, timestamps and sanitized data. The current server requires a timestamp;
session-scoped authorization and graph storage also require `data.session_id`.
Include a stable occurrence ID in `data` when two otherwise identical events are
distinct. An optional `working_dir` is metadata outside the v1 key; omit it when
unknown. Neither the helper nor client reads application state or chooses a
destination, privacy policy, local spool, fan-out or retry schedule.

`ingest` makes one request, using the existing static-key or `auth_strategy`
credential resolution. It does not follow redirects or retry. Failures use
`CIClientError`, including `invalid_payload` for a non-object or non-JSON caller
envelope (before auth/network), and HTTP status/retry-after metadata when supplied. A
timeout or connection loss can have an unknown acceptance outcome: an explicit
retry should reuse the persisted envelope, including its original key. Custom
server-compatible envelopes and idempotency keys are also accepted.

The returned receipt retains the server's exact status: HTTP 202 `queued` reports
durable queue acceptance, while `duplicate` reports recognition of an existing
key, not a new append. At the currently tested server revision, a duplicate alone
cannot prove durable acceptance after an earlier append failure. Neither proves
graph indexing has finished. Deduplication
scope, retention and crash behavior belong to the server; this API does not
promise exactly-once delivery. See the [live validation and server
limitations](docs/lanes/public-event-ingestion/README.md).

Synchronous applications can call `asyncio.run(client.ingest(payload))` when they
do not already have a running event loop. There is no synchronous ingestion API.

### Mounting the telemetry hook

When integrating this hook from Python rather than through the bundle CLI, call `mount()` directly.

```python
from amplifier_module_hook_context_intelligence import mount
```

Signature:

```python
async def mount(coordinator, config: dict) -> cleanup_fn
```

`mount()` returns an async cleanup coroutine that **must** be awaited when the session ends — it drains in-flight HTTP dispatches and closes the persistent HTTP client.

### Minimal — JSONL only

```python
cleanup = await mount(coordinator, config={})
# ... session runs ...
await cleanup()
```

With an empty config dict the hook resolves everything from `coordinator.config` and the working-directory slug.

### Full config dict

All keys are optional. Omitted keys fall through to `coordinator.config` then to built-in defaults:

```python
config = {
    # Server forwarding — omit entirely to disable
    "context_intelligence_server_url": "http://localhost:8000",
    "context_intelligence_api_key": "your-api-key",

    # Workspace — written into every events.jsonl record and metadata.json
    # Omit to fall back to coordinator.config["workspace"], then project_slug
    "workspace": "my-project",

    # Storage (default: ~/.amplifier/projects)
    "base_path": "/var/data/amplifier/projects",

    # Durable server-forwarding diagnostics log — a SEPARATE sink from events.jsonl.
    # Per-day forwarding-YYYY-MM-DD.jsonl recording auth failures / give-ups /
    # permanent rejects (with destination name + url + HTTP status + session id).
    # Default: ~/.amplifier/context-intelligence-logs
    "forwarding_log_dir": "/var/log/amplifier/context-intelligence-logs",

    # Tuning — all optional
    "log_level": "WARNING",
    "exclude_events": ["context:compaction"],
    "dispatch_timeout": 30,          # HTTP write-phase budget (s), default 10.0
    "dispatch_read_timeout": 20,     # HTTP read-phase budget (s), default 10.0 — raise for slow/remote servers
    "close_drain_timeout": 30,       # shutdown flush window (s), default 20.0 — ceiling, not a fixed wait
    "dispatch_failure_threshold": 3,
}
```

> **Deploying against a remote or Azure-hosted server?** For the tuning knobs above,
> auth diagnosis, and a probe cookbook, see
> [Troubleshooting remote / Azure-deployed servers](docs/remote-server-troubleshooting.md).

```python

cleanup = await mount(coordinator, config=config)
await cleanup()
```

### Workspace via coordinator.config

When workspace varies at runtime (e.g., multi-tenant apps), omit `workspace` from the config dict and set it on the coordinator instead. It is consulted as the middle fallback:

```python
coordinator.config["workspace"] = tenant_id   # priority 2 — used when config["workspace"] is absent

cleanup = await mount(coordinator, config={
    "context_intelligence_server_url": "http://localhost:8000",
    "context_intelligence_api_key": "your-api-key",
})
```

### Accessing resolved values

`mount()` registers a `HookConfigResolver` as the `context_intelligence.hook_config_resolver` capability:

```python
resolver = coordinator.get_capability("context_intelligence.hook_config_resolver")
resolver.workspace                  # resolved workspace string
resolver.base_path                  # resolved Path object
resolver.session_dir("abc-123")     # Path to a session's CI directory
```

---

## Configuration reference

The `config` dict passed to `mount()` uses the same keys as the `overrides.hook-context-intelligence.config` block in `settings.yaml`. The hook is a **pure mount-config consumer**: it reads only this config dict (plus coordinator capabilities) and does **not** read environment variables or `settings.yaml` itself. Environment variables reach the config only because the shipped behavior YAML (and any `settings.yaml` override) reference them through `${VAR}` / `${VAR:default}` placeholders, which the Amplifier app-cli expands before `mount()` is called. There is **no** automatic `AMPLIFIER_CONTEXT_INTELLIGENCE_<KEY>` → config-key mapping — an env var with no corresponding `${VAR}` placeholder in the active config never reaches the hook. The **Env var** column below names the variable each shipped placeholder reads.

#### Recording hook switch

| Key under `overrides.hook-context-intelligence.config` | Type | Default |
|---|---|---|
| `enabled` | exact string `all`, `none`, `disk-only`, or YAML boolean | `all` |

```yaml
overrides:
  hook-context-intelligence:
    config:
      enabled: disk-only
```

**Recording contract (P2-INSTALLER-BUNDLE-OUTPUTS-1 r4, retaining r3 boolean behavior).**
This is one hook setting, not separate local and remote switches:

| Value | Recording subscriptions | Eligible local originals + metadata | Remote recording |
|---|---|---|---|
| `all`, `true`, or omission | Ordinary handlers and event filters | Ordinary capture | Fan out to every matching destination, respecting include/exclude rules |
| `none` or `false` | Zero recording handlers | No capture writes | No recording dispatchers or attempts |
| `disk-only` | Ordinary handlers and event filters | Ordinary capture | No recording dispatchers or attempts, even when multiple destinations match |

Use `enabled: all` or `enabled: none` in the same one-key override above to
select the other modes. Strings must be exact lower-case literals. Unknown strings
and all other non-boolean values (including `null`, numbers, and quoted `"false"`
or `"true"`) are mount errors with an explicit `enabled` diagnostic **before
recording or transport setup**; they must not silently enable recording.

The setting covers named destinations and the legacy single-server scalar path.
In `disk-only`, re-evaluating routes through `set_ingestion_filters` in the same
session must not create dispatchers or attempt forwarding; the reported `active`
list is `[]`. Supported filter edits can still update routing configuration;
they do not override the recording mode. There must be no forwarding-attempt
diagnostics when no forwarding was attempted. This is not a ban on unrelated
authorized reads or their diagnostics.

The switch does not edit saved named destinations, delete records, disable native
Amplifier history, or remove authorized read access (including reads by saved
destination name). A subscribed handler that merely drops its input does not meet
`none`. Start a new session for a changed mode; it does not unsubscribe a running
session or recall a pending send. Returning to `all` records new events without
automatically backfilling events from `none` or local originals from `disk-only`.
This bundle hook setting does not control the independent
`context-intelligence-amplifier` integration.

#### Server forwarding — `destinations`

`destinations` is a dict keyed by destination name, under `overrides.hook-context-intelligence.config`. Each value is a dict with these keys:

| Sub-key | Required | Default | Description |
|---------|----------|---------|-------------|
| `url` | yes | — | Base URL of the CI server for this destination. |
| `api_key` | yes | — | Bearer token for this destination. Sent as `Authorization: Bearer <value>` on that destination's POSTs only — because each destination references its own `${VAR}`, distinct keys never cross between servers. |
| `include` | no | *(none — matches nothing)* | `.gitignore`-style patterns matched against the session's working directory. The destination is a candidate when any pattern matches; an omitted or empty `include` matches **nothing** (fail-closed) and the destination is inactive — set `include: ["**"]` explicitly to match every session. |
| `exclude` | no | `[]` | `.gitignore`-style patterns; if any matches, the destination is dropped for that session (**exclude wins**). |

```yaml
# ~/.amplifier/settings.yaml — route different projects to different servers
overrides:
  hook-context-intelligence:
    config:
      workspace: "my-project"          # optional — auto-resolved if omitted
      destinations:
        personal:
          url: "http://localhost:8000"
          api_key: "${PERSONAL_CI_KEY}"   # secret lives in keys.env, referenced here
          include: ["**"]                 # all sessions...
          exclude: ["**/client-*/"]       # ...except any client-* project dir and below
        team:
          url: "https://ci.team.example"
          api_key: "${TEAM_CI_KEY}"
          include: ["**/work/"]           # only sessions under a "work" directory
```

**Routing.** In `all` mode, the hook derives a match key from the session's working directory (the `session.working_dir` capability) and tests it against every destination. A destination is **active** for a session iff the working dir matches an `include` pattern **and** does not match an `exclude` pattern — **exclude wins, per destination**. The session's events are sent to **every** active destination (true fan-out): a session can match zero, one, or several. Both `all` and `disk-only` write eligible local JSONL regardless of how many destinations match; `disk-only` keeps every remote recording destination inactive.

**Pattern semantics — `.gitignore` rules.** `include` / `exclude` patterns use `.gitignore` (gitwildmatch) semantics, matched against the session's working **directory**:

| Pattern | Matches |
|---------|---------|
| `foo/`, `foo`, `**/foo/`, `**/foo` | the directory `foo` **and everything beneath it** |
| `**` | every session |
| empty `include` list | nothing (the destination is inactive) |

Prefer the trailing-slash directory form (e.g. `**/work/`) to mean "this project and all its sessions" — it matches whether the session is launched from the project **root** or any subdirectory. (A pattern that targets only contents, like `**/work/**`, still also matches the directory itself here, because the match key is a directory.)

**Defaults & validation.** An omitted or empty `include` matches **nothing** — the destination never receives events (fail-closed); to receive everything, set `include: ["**"]` explicitly. Validation logs a per-destination WARNING when this happens (an inactive destination is legal, just easy to configure by accident). Omitted `exclude` defaults to none. After `${VAR}` expansion, a `destinations` entry whose `url` **or** `api_key` is empty is a **mount error** (fail-fast, naming the offending destination). With no `destinations` configured, the hook is local-JSONL-only. (The legacy scalar path synthesizes its single `default` destination with `include: ["**"]` — see [Deprecated — legacy single-server scalars](#deprecated--legacy-single-server-scalars) below — and is intentionally more lenient on url/api_key.)

**Per-project override.** Because `destinations` is keyed by name, a project `.amplifier/settings.yaml` can override a single destination's `include`/`exclude` (e.g. `destinations.team.include`) without restating the others — the app-cli deep-merges user → project settings.

> **Secrets:** keep `api_key` values in `~/.amplifier/keys.env` and reference them via `${VAR}` in `settings.yaml`. Never write a literal key into `settings.yaml`.

#### Authentication — `auth_mode` / `auth_resource`

Each **target** chooses its authentication mode **independently** — every hook `destination` (the write path) and every query-tool `source` (the read path). A mixed fleet is fine: reach one server with a static key and another with a Microsoft Entra bearer token. A target is **never** both at once.

| Mode | Selected by | Credential |
|------|-------------|------------|
| **`static`** | `auth_mode: static` — the **default**, unchanged | the target's `api_key`, sent as `Authorization: Bearer <api_key>` |
| **`entra`** | `auth_mode: entra` | a Microsoft Entra bearer token via `DefaultAzureCredential`, requested for the audience named by `auth_resource`. Works both interactively (developer `az login`) and non-interactively (managed identity / workload identity / service principal) with no config change |

Two new per-target keys (valid on both `destinations` entries and `sources` entries):

| Sub-key | Required | Default | Description |
|---------|----------|---------|-------------|
| `auth_mode` | no | `static` | `static` (use `api_key`) or `entra` (use a Microsoft Entra bearer token). |
| `auth_resource` | **only when `auth_mode: entra`** | — | The Entra audience the token is requested for — `api://<server-app-client-id>`. |

Both values support `${VAR}` / `${VAR:default}` environment substitution, exactly like `api_key` — e.g. `auth_resource: "${CI_AUTH_RESOURCE}"`.

```yaml
# ~/.amplifier/settings.yaml — a mixed fleet: one static destination, one Entra destination,
# plus an Entra read source. auth_mode is chosen per target.
overrides:
  hook-context-intelligence:
    config:
      destinations:
        local-dev:                       # static (default)
          url: "http://localhost:8080"
          api_key: "${MY_CI_KEY:}"
          include: ["**"]
        azure-team:                      # entra
          url: "https://ci.example.com"
          auth_mode: entra
          auth_resource: "api://<server-app-client-id>"
          include: ["**"]
  tool-context-intelligence-query:
    config:
      sources:
        azure-team:
          url: "https://ci.example.com"
          auth_mode: entra
          auth_resource: "api://<server-app-client-id>"
```

**Fail-loud.** A misconfigured target is a **mount error** (fail-fast, naming the offending target): `entra` with an empty `auth_resource`, or `static` with an empty `api_key` — evaluated after `${VAR}` expansion. The hook never silently sends an empty or blank bearer.

> **Entra mode works both interactively and non-interactively.** It acquires the bearer token via azure-identity's `DefaultAzureCredential`, which walks a credential chain: environment-variable service principal → managed identity → workload identity (federated OIDC) → shared token cache → `az login`. So the **same** `auth_mode: entra` serves a developer (falls through to `az login`, yielding a *delegated user* token) **and** a hosted app such as Resolve (managed identity / workload identity, yielding an *app-only service* token with a `roles` claim) — with no config change.
>
> **Non-interactive (app-to-app / M2M) prerequisite.** A hosted identity must be granted an **application** app-role (e.g. `Contributor` for write, `Reader` for read) on the server's Entra App Registration — the server authorizes app-only tokens on the `roles` claim. Ensure the runtime environment exposes a non-interactive credential `DefaultAzureCredential` can find (managed identity, workload identity, or `AZURE_*` env vars). CI/CD or hosts that have *no* Azure identity at all can still use a static `api_key`.
>
> **Server-side prerequisite.** Entra mode requires the **server** to be configured to validate Entra tokens (`auth_mode=entra`). Against a server that only accepts static keys, use `auth_mode: static`.

#### Token caching & refresh (Entra)

Entra mode (`auth_mode: entra`) caches the bearer token **in memory, per process** — shared across a session and its in-process subsessions. (The `static` `api_key` path holds a constant key: nothing is cached or refreshed.)

The cached token is **reused until shortly before it expires** (Azure CLI tokens typically live ~60–90 min), then **refreshed automatically on the next request**. Net effect: the `az` credential is invoked **at most once per token lifetime per process**, not on every request — so auth adds no meaningful latency to the hot path.

The refresh safety window is tunable via the env var **`AMPLIFIER_CONTEXT_INTELLIGENCE_TOKEN_REFRESH_MARGIN_S`** (default **300** seconds): the token is refreshed once it is within this many seconds of expiry.

```bash
# ~/.amplifier/keys.env — refresh 600s (10 min) before expiry instead of the default 300s
AMPLIFIER_CONTEXT_INTELLIGENCE_TOKEN_REFRESH_MARGIN_S=600
```

**Fail-loud.** If a refresh fails (e.g. your `az` session has expired or you ran `az logout`), the error surfaces — a stale or empty token is never sent. Re-running `az login` resolves it.

**Switching `az account` / tenant mid-session.** Because the token is cached, a freshly switched identity is **not** picked up until the cached token refreshes (within `~margin` of expiry); until then, events would be attributed to the previously cached identity. To switch identities immediately, **start a new session** — a fresh process resets the cache.

#### Other config keys

| Key | Source | Default | Description |
|-----|--------|---------|-------------|
| `workspace` | `${...}` placeholder, e.g. `${AMPLIFIER_CONTEXT_INTELLIGENCE_WORKSPACE}` | *(auto)* | Written into every `events.jsonl` record and `metadata.json`. Resolution: `config["workspace"]` → `coordinator.config["workspace"]` → `project_slug`. |
| `log_level` | `${...}` placeholder | `INFO` | Hook logging level. |
| `base_path` | direct value | `~/.amplifier/projects` | Root directory for local JSONL output. |
| `forwarding_log_dir` | `${...}` placeholder, e.g. `${AMPLIFIER_HOME}/context-intelligence-logs` | `~/.amplifier/context-intelligence-logs` | Directory for the **durable server-forwarding diagnostics log** — a per-day `forwarding-YYYY-MM-DD.jsonl` recording auth failures, give-ups, permanent rejects, and auth-token-unavailable events (each with the destination **name AND url**, HTTP status, and session id). This is a **separate sink from `events.jsonl`** (which holds intercepted events and is itself forwarded — operational errors never go there). Consolidated across destinations and sessions; append-only; best-effort (a write failure never disrupts dispatch). Resolution mirrors `base_path`: `config` → `coordinator.config` → default; an unexpanded `${...}` placeholder falls back to the default silently. Use it to diagnose a stuck/misrouted destination after the session has ended. |
| `exclude_events` | direct value | `[]` | fnmatch patterns for events to suppress (event names, not paths). |
| `dispatch_timeout` | `${...}` placeholder | `30` | HTTP write timeout (seconds) for server dispatch uploads. |
| `dispatch_connect_timeout` | `${...}` placeholder | `3.0` | HTTP connect timeout (seconds) for the TCP/TLS connect phase of server dispatch. Raised from the legacy hardcoded 0.5 s: a too-tight connect budget manufactures spurious `httpx.ConnectTimeout` → TRANSIENT failures (the `"unreachable, retrying with backoff"` warning) against a **healthy** server, especially for cross-region, Entra-authenticated calls over VPN/proxy. Classified TRANSIENT and retried; clamped to a `0.1` s floor. Raise it further on slow networks. |
| `dispatch_read_timeout` | `${...}` placeholder | `10.0` | HTTP read timeout (seconds) for server dispatch. Raised from the legacy hardcoded 3.0 s to avoid spurious read-timeout failures on slow server responses; classified TRANSIENT and retried. `pool` (0.5 s) remains fixed; `connect` is configurable via `dispatch_connect_timeout` (above). |
| `dispatch_failure_threshold` | `${...}` placeholder | `3` | Consecutive **transient** failures before the worker enters DEGRADED state and emits a warning notice; also gates the persistent-401 auth-escalation. Does **not** disable dispatch — dispatch is never permanently disabled. |
| `dispatch_queue_capacity` | direct value | `256` | Maximum queued HTTP dispatches per destination. Clamped to `>= 1` (a value of `0` would be unbounded). When full, the newest event is dropped (durable in `events.jsonl`) and a rate-limited warning is logged naming the real storage path; dispatch is **never** disabled. |
| `dispatch_backoff_initial` | `${...}` placeholder | `1.0` | Initial backoff sleep (seconds) for the first DEGRADED retry. |
| `dispatch_backoff_max` | `${...}` placeholder | `30.0` | Maximum backoff sleep (seconds); the cap for capped full-jitter backoff. |
| `dispatch_backoff_jitter` | `${...}` placeholder | `true` | Enable full-jitter backoff. Set `false` to use a fixed `dispatch_backoff_initial` sleep per retry. String-aware: `"false"`, `"0"`, `"no"`, `"off"` (any case) are treated as `false`. |
| `close_drain_timeout` | direct value | `20.0` | Shutdown grace period (seconds) for draining queued HTTP dispatches. A **ceiling, not a fixed wait** — `close()` returns as soon as the queue empties, so a healthy localhost drain never spends it. Sized for a SHORT tail on a remote (Azure/APIM+Entra) round trip; it does **not** drain a deep backlog. |

> The **Source** column shows how a value reaches the config: a `${VAR}` placeholder in the YAML (expanded by app-cli from `keys.env`/environment), or a direct literal value. There is **no** automatic `AMPLIFIER_*` env-var → config mapping; only `${VAR}` placeholders present in the active config are read.

#### Deprecated — legacy single-server scalars

Supported for back-compat; prefer `destinations`. When set **and** no `destinations` block is present, these synthesize a single `default` destination with `include: ["**"]`.

| Key | `${...}` placeholder used by shipped YAML | Behavior |
|-----|-------------------------------------------|----------|
| `context_intelligence_server_url` | `${AMPLIFIER_CONTEXT_INTELLIGENCE_SERVER_URL:}` | Base URL of the single legacy server. |
| `context_intelligence_api_key` | `${AMPLIFIER_CONTEXT_INTELLIGENCE_API_KEY:}` | Bearer token for it. |

Legacy degradation (differs from `destinations`): if `context_intelligence_server_url` is set but `context_intelligence_api_key` is empty after expansion, the hook **degrades to local-only and logs a WARNING — it does not fail to mount** (an empty `url`/`api_key` inside a `destinations` entry *is* a hard mount error).

---

#### Query tools (`graph-query`, `blob-read`) — read-side endpoint

The hook config above governs **where events are written** (the upload / fan-out side). The **query tools** `graph_query` and `blob_read` (both mounted by the `tool-context-intelligence-query` module) are the **read side** — they call a Context Intelligence server to answer graph queries and fetch blobs. They share a single `ToolConfigResolver` built once in `mount()`, so **a single config namespace** (`overrides.tool-context-intelligence-query.config`) serves both tools. They resolve their `(server_url, api_key)` independently per field, **explicit-read-config first**, and the chain is designed so that **configuring `destinations` alone is enough** — you do **not** have to repeat the endpoint for queries:

| Order | Source | Notes |
|-------|--------|-------|
| **1** | The `source`-selected entry, resolved across the **whole connectable pool** — the tool's own `sources` **and** the hook's `destinations`, merged by name (a `sources` entry wins on a name collision) — see [`sources`](#query-tools-graph-query-blob-read--read-side-endpoint) below for the full selection rules. | The explicit read override. Wins when set — `source=<name>` can name a `sources` entry **or** a hook `destination`. Applies to both `graph_query` and `blob_read` — pass `source=<name>` per call whenever the pool has 2+ configured sources. |
| **2** | First entry of the hook's `destinations` block | **The common case** — queries follow the same server you upload to, with zero extra config. This is the bridge that makes a `destinations`-only setup "just work" for reads. |
| **3** | Env `AMPLIFIER_CONTEXT_INTELLIGENCE_SERVER_URL` / `AMPLIFIER_CONTEXT_INTELLIGENCE_API_KEY` | Single canonical last-resort fallback (reached via `${VAR}` placeholders in the shipped YAML, same convention as everywhere else). |
| — | else | `configuration_error: "context-intelligence server URL not configured"`. |

Each field walks the chain independently (a tier that supplies a `url` but no `api_key` lets `api_key` fall through). **Env is a true fallback — it never outranks the hook destination** (tier 2). There are **no** `*_PRIVATE_*` environment variables; the only env names consulted are the canonical `AMPLIFIER_CONTEXT_INTELLIGENCE_SERVER_URL` / `_API_KEY`.

**`sources`** is a mapping keyed by name, mirroring the hook's `destinations` shape. Configure one
entry for the common case, or 2+ entries when queries must be able to target different servers.
**The read path does not fan out** — each `graph_query` / `blob_read` call still queries exactly
one source per invocation — but which one is now explicit rather than an accident of insertion
order:

| Configured sources | `source` argument passed | Result |
|---|---|---|
| 0 | omitted | Falls through to the hook's first `destination` (no fail-loud, regardless of how many destinations are configured), then env if there are no destinations either. |
| 0 | a name | You can still target a **specific destination** — `source=<destination-name>` resolves it from the connectable pool (`sources` ∪ `destinations`) even with zero `sources` configured. It is **not** an n/a case. Unknown name → error enumerating the whole connectable set. |
| 1 | omitted | That one source is used — no selector needed. |
| 1 | a name | Resolved across the whole connectable pool (the one configured source, or any hook `destination`). Used if the name matches; **error enumerating the whole connectable set (sources + destinations) if it doesn't.** |
| 2+ | a name | Resolved across the whole connectable pool; the named entry (source or destination) is used if found; **error enumerating the whole connectable set if not** — never silently substitutes a different source. |
| 2+ | omitted | **Error: `ambiguous_source_selection`.** With 2+ sources configured, a selector is required — there is no implicit "default" source chosen by insertion order. |

A misconfigured source (missing `url`, missing `api_key`/`auth_resource`) only blocks queries that
target **that** source by name — it does not block queries against other, correctly configured
sources (a startup-time WARNING is still logged for every misconfigured entry so operators see
typos immediately).

In most setups you configure nothing here: **with no `sources` set, the read tools use the first configured `destination` in the hook config as their read source** (tier 2 below). Reach for `sources` only when the read endpoint must differ from the upload destination (e.g. a read replica or a debugging override) — it overrides the **read path only** and does not change where the hook uploads:

```yaml
# ~/.amplifier/settings.yaml — only needed when queries must hit a DIFFERENT server than uploads.
# One config namespace covers both graph_query and blob_read tools — configure once.
overrides:
  tool-context-intelligence-query:
    config:
      sources:
        default:
          url: "http://read-replica.example.com"
          api_key: "${CI_READ_KEY}"        # secret lives in keys.env, referenced here
        archive:                            # a second source — now a first-class capability
          url: "http://archive-ci.example.com"
          api_key: "${CI_ARCHIVE_READ_KEY}"
```

```
# With 2+ sources configured (as above), every graph_query / blob_read call MUST pass
# `source`:
#   graph_query(query="...", source="default")
#   graph_query(query="...", source="archive")
# Omitting `source` here raises an error enumerating "default" and "archive".
```

| Sub-key | Required | Default | Description |
|---------|----------|---------|-------------|
| `url` | yes | — | Base URL of the CI server the query tool reads from. |
| `api_key` | yes | — | Bearer token for read requests to that server. |

With exactly one `sources` entry configured, `source` is optional on every call. With 2+ entries,
`source` is required on every call — see the table in [§4.1 above](#deprecated--legacy-single-server-scalars).

**Legacy back-compat (read side):** with no `sources` key present, explicit top-level scalars on the tool config (`context_intelligence_server_url` + `context_intelligence_api_key`, **both** required) synthesize a single `default` read entry at tier 1 — symmetric to the hook's legacy synthesis. With neither set, resolution falls through to the hook destination (tier 2) and then env (tier 3).

> **Most users configure nothing here.** A single hook `destinations` entry already powers both upload and query. `sources` exists only for the read-replica / split-endpoint case.

#### Read-path contract — success and failure envelopes

Both `graph_query` and `blob_read` resolve their connection via `resolve_query_connection()`
(the single-endpoint selection described above) and return a JSON-serializable result —
they never raise. Every result names the resolved endpoint's provenance as a `source` block:
`{"name": ..., "url": ..., "origin": "source" | "destination" | "env"}`.

**Success:**

```python
# graph_query
{"source": {"name": "default", "url": "...", "origin": "destination"}, "rows": [...]}

# blob_read
{"path": "<os-temp-dir>/ci-blobs/<session_id>/<key>.json", "source": {"name": "default", "url": "...", "origin": "destination"}}
```

**`list_sources: true`** (either tool) returns the whole connectable pool instead of
running a query — no `api_key` is included:

```python
{"connectable_set": [{"name": "default", "url": "...", "origin": "destination"}, ...]}
```

**Fail-loud read path.** A down, slow, or rejecting endpoint never returns a silent
empty result — it returns `success: false` with a typed `error`:

```python
{"success": false, "error": {"type": "connection_error", "message": "...", "source": {...}}}
```

`error.type` is one of `connection_error | timeout | http_status | decode_error` for
transport failures. A genuine empty `200` response still succeeds (empty rows / an
empty-but-valid blob is not treated as an error). The `error` payload carries the resolved
`source` block **only once an endpoint has actually been resolved** — post-resolution
failures (the transport errors above, plus `validation_error` and `uri_error`) carry it;
pre-resolution failures (an unknown `source=` name, `ambiguous_source_selection`,
`configuration_error`) do not, since no endpoint was chosen.

**Graph-query HTTP timeout.** `graph_query` falls back to **120 seconds**; blob,
identity, and upload defaults remain **30 seconds**. Precedence for a graph call:
top-level per-call `request_timeout` → tool config `request_timeout` → coordinator
config `request_timeout` → `AMPLIFIER_CONTEXT_INTELLIGENCE_QUERY_TIMEOUT` → 120.
The shared operator setting also applies to blob/identity reads, with their 30-second
fallback; it does not change the hook's separate write-side `dispatch_*` timeouts.

Operator config/env retains coercion: numeric strings are accepted; finite values
below 0.1 seconds (including zero/negative) clamp to 0.1. Absent settings proceed
down the precedence chain. At the selected tier, an unparseable or non-finite
value falls back to the operation default, not a lower-precedence setting.
In contrast, an explicit **per-call** value must be a positive finite JSON number:
strings, booleans, null, zero, negatives, and non-finite values return
`validation_error` without sending the query. A valid call override is not clamped
to 0.1 and does not persist. Put it at the top level, **not inside `params`**:

```json
{
  "query": "MATCH (s:Session {workspace: $workspace})\nRETURN s.node_id AS session_id ORDER BY session_id LIMIT 25",
  "workspace": "demo-workspace",
  "params": {},
  "request_timeout": 2.0
}
```

That short budget is illustrative, not a retry recommendation. This is an **HTTP
operation/phase timeout**, not a database execution or total-query deadline.
Authentication and gateways have independent budgets; database work may continue
after the client times out. The tool neither rewrites nor automatically retries queries.

On `error.type=timeout`, `error.request_timeout` reports the **effective value for
that call** and `error.retry_hint` explains the safe next steps; both also appear
in the agent-visible message. Inspect explicit workspace predicates, selective
anchors, projections, bounded paths, and pagination first. `LIMIT` bounds output,
not scans, joins, procedures, or aggregation work; counts are not necessarily cheap.
Only if an intentionally complex query still warrants more time and retrying is safe,
make **at most one deliberate retry**, preserving query intent, source, workspace,
and parameters, with an explicit finite timeout **larger than the reported value**.
There is no universally sufficient retry value and no obligation to retry.

A timeout alone does not mean the server is down. Empty successful rows are scoped
data, not an outage; auth/HTTP/connection/decode errors require their own diagnosis,
not blind timeout escalation. If necessary, use local fallback only for the affected
query. See the graph-query skill for typed, tied-key pagination and its consistency limits.

#### Graph-query skill — vendored statically (no configuration)

The `graph-analyst` agent uses a `context-intelligence-graph-query` skill that documents the Cypher patterns it issues. That skill is **vendored statically** in this repo at `skills/context-intelligence-graph-query/SKILL.md` (sourced from the [Context Intelligence Server](https://github.com/microsoft/amplifier-context-intelligence) repo's `main` branch). The bundle's behaviors deliver it at compose time — there is **no runtime skill fetching, syncing, or configuration knob**.

The vendored file carries its own leading **no-server guidance block**: when no graph server is configured for the session, the skill instructs the agent to delegate to `session-navigator` rather than attempt Cypher against an unreachable server.

> **Telemetry hook does not load skills.** The `hook-context-intelligence` module is **pure telemetry** — event capture and `destinations` fan-out only — and performs no skill loading.

---

## Server dispatch

### Dispatch isolation

The hook isolates server traffic behind a single bounded background worker per session. The event callback only appends local JSONL and enqueues best-effort HTTP work — it never waits for a server round trip. The worker lazily creates a persistent `httpx.AsyncClient`, reuses one keep-alive connection, and serializes POSTs to avoid unbounded task growth when the server is slow or unavailable.

HTTP timeouts are phase-specific: a configurable `dispatch_connect_timeout` for the `connect` phase (default 3.0 s), a fixed short `pool` bound (0.5 s), a configurable `dispatch_read_timeout` for the `read` phase (default 10.0 s; see config table above), and `dispatch_timeout` applied to the `write` phase so larger payload uploads do not fail prematurely.

Each live POST carries a deterministic `idempotency_key` derived from the sanitized event envelope. The server may use it to suppress duplicate live submissions while still allowing explicit replay from local `events.jsonl`.

If the dispatch queue fills, the newest event is dropped (it remains durable in `events.jsonl`) and a rate-limited warning is logged naming the real storage path. Dispatch is **never** permanently disabled.

### Connection reuse

The worker uses lazy creation: it creates an `httpx.AsyncClient` on the first dispatch request and keeps it alive for the entire session lifetime. This avoids opening a connection before any events arrive. TCP connection pooling means a single keep-alive connection is reused for all POSTs rather than opening a new one per event. The client is closed via `aclose()` during session finalization.

### Auto-recovery dispatch

**Architecture.** Each destination gets a dedicated `_DestinationDispatcher` that owns a single background worker draining a bounded `asyncio.Queue` (default capacity 256, clamped `>= 1`). The event callback (`__call__`) only appends local JSONL and enqueues best-effort HTTP work — it never blocks, never waits for a network round trip. The local `events.jsonl` is the durable backstop; server delivery is always best-effort.

**Flow.** `_post()` classifies every attempt into one of three outcomes:

- **DELIVERED** (2xx): reset failure counter and backoff; emit a RECOVERY notice if returning from DEGRADED state ("Reconnected — resuming delivery"); worker resumes draining the queue.
- **TRANSIENT** (connect/read/write/pool timeouts, 5xx, 429, 401): worker performs **retry-in-place** — it holds the in-flight event in a local variable and sleeps a capped full-jitter backoff (`dispatch_backoff_initial` → `dispatch_backoff_max`) before retrying the same event. The event is never re-queued and ordering is preserved by construction. After `dispatch_failure_threshold` consecutive transient failures the worker enters **DEGRADED** state and emits a DEGRADED notice once per continuous failure episode. Persistent-401 escalation: if `>= dispatch_failure_threshold` consecutive 401s are observed a rate-limited WARNING ("check credentials") is emitted at most once per 60 s.
- **PERMANENT** (403, 3xx redirect, 400, 413, 422): loud rate-limited log; skip event, call `task_done()`, advance to the next. Dispatch is **never** permanently disabled.

**Overflow.** When the in-memory queue is full, the newest event is dropped using the drop-newest strategy (oldest events in the queue are preserved in delivery order). The dropped event remains durable in `events.jsonl`. A rate-limited WARNING names the real storage path and the recovery command: `context-intelligence-upload --path <storage path>`.

**Shutdown.** When `close()` is called the worker is given a bounded drain window (`close_drain_timeout`, default 20.0 s — a ceiling, not a fixed wait: `close()` returns the moment the queue empties) to finish in-flight work. Cancellation-safe: a sleeping backoff is cancelled cleanly. If any events remain undelivered an honest WARNING is emitted with a precise count (`queued + in-flight + overflow-dropped`) and the real storage path.

**Timeouts (all phases).** Connect: `dispatch_connect_timeout` (configurable, default 3.0 s; previously hardcoded 0.5 s — raised to prevent spurious connect-timeout failures on cross-region/VPN/proxy paths). Pool: 0.5 s (fixed). Write: `dispatch_timeout` (configurable, default 30 s). Read: `dispatch_read_timeout` (configurable, default 10.0 s; previously hardcoded 3.0 s — raised to prevent spurious read-timeout failures on slow server responses).

**Idempotency contract:** each POST carries a deterministic `idempotency_key` (SHA-256 over `{event, workspace, data}`). Retries are safe — the server can suppress duplicate deliveries. (The "single server-side record" guarantee is an assumption verified by the real-server E2E tests, not the unit suite.)

**Known limitation:** during a prolonged outage, once the bounded in-memory queue fills, the newest events are dropped from the queue but remain durable in `events.jsonl`. Recover them after the outage with `context-intelligence-upload --path <real storage path>` (--server-url/--api-key come from flags or env/config).

**Sustained-outage visibility.** The circuit breaker described above only opens on a *hard* (deterministic auth) failure ratio — a down/unreachable server produces *transient* network-error/timeout outcomes, which never feed that breaker, so it can retry the same event silently forever with capped backoff. This is exactly what happened in a real incident: a server was down for ~2 days and the only signal was a single rate-limited INFO line per session — nobody noticed for two days. Two independent, additive signals close that gap without changing retry/backoff timing or breaker state:

- **Escalation to ERROR.** Once a destination has been continuously DEGRADED for more than 5 minutes (`_DEGRADED_ESCALATION_SECONDS`), the routine per-episode INFO notice escalates to a rate-limited (60 s) `logger.error()` naming events dropped so far, whether the circuit breaker is open, and how long delivery has been failing.
- **Durable `forwarding-YYYY-MM-DD.jsonl` records.** The same escalation, and every degraded/undelivered session shutdown, also writes a durable record (`sustained_delivery_failure` while a session runs; `shutdown_undelivered` when it ends) to the consolidated forwarding-diagnostics log described in the config table above. Console warnings vanish once a process exits; these records don't — every short-lived session that ends mid-outage leaves one line in that day's file, so a multi-day outage across many discrete sessions (the exact shape of the real incident: no single long-lived process to watch) still leaves an aggregable trail an operator (or a monitoring script tailing/grepping that file) can find.

> Recovering an older **legacy `hooks-logging`** archive instead of a native one? It can be imported non-destructively with `--format logging-hook` — see [Legacy hooks-logging import](modules/tool-context-intelligence-upload/README.md#legacy-hooks-logging-import---format-logging-hook) in the upload tool README.

See [`docs/dispatch-circuit-breaker.dot`](docs/dispatch-circuit-breaker.dot) for the updated dispatch flow and [`docs/dispatch-auto-recovery-lifecycle.dot`](docs/dispatch-auto-recovery-lifecycle.dot) for the consolidated auto-recovery lifecycle (HEALTHY → DEGRADED → RECOVERY → OVERFLOW → SHUTDOWN).

### Client queue vs. server spool — two different backlogs

This distinction is easy to conflate and has real diagnostic cost when it is: **two entirely different queues sit on either side of the wire**, and a healthy client tells you *nothing* about the health of the other one.

| | **Client-side dispatch queue** (this hook) | **Server-side spool** (Context Intelligence server) |
|---|---|---|
| What it is | An in-memory `asyncio.Queue` per destination, inside this process | The server's own durable on-disk ingest spool |
| Bounded? | Yes — `dispatch_queue_capacity` (default 256) | No — unbounded by default |
| On overflow | Drops the newest event (see **Overflow** above); event remains durable in local `events.jsonl` | Grows without limit |
| Survives process exit? | No — purely in-memory, gone the instant this process exits | Yes — durable on disk |
| Visible to this client? | Yes — this is what `dispatch_queue_capacity`, `_overflow_dropped`, and the visibility signals above describe | **No — completely invisible to the client.** The hook has no capability to observe, query, or bound the server's spool. |

This is not a hypothetical distinction: in the same real incident referenced above, the server's own on-disk spool grew to **38 GB and OOM-killed the server process** — a failure mode entirely on the server side of the wire, which nothing described in this README (client queue depth, circuit breaker state, dispatch backoff) can detect or report, because the client never sees it. A healthy-looking client (durable local JSONL, isolated per-destination queues, no dropped events) tells you only that *this side* is working; it says nothing about whether the server is keeping up with what it's receiving.

**Recovering after an outage on either side:** local `events.jsonl` is the durable source of truth regardless of which side failed. Once the server (and its spool) are healthy again, replay any events this client dropped (or that accumulated while dispatch was disabled) with:

```bash
context-intelligence-upload --path <storage path> --server-url <url> --api-key <key>
```

(`--server-url`/`--api-key` may also come from env/config — see `context-intelligence-upload --help`.) This reads directly from `events.jsonl`, so it recovers correctly whether the gap was caused by the client's bounded queue dropping events, the destination being unreachable for the whole session, or the server having been down/unhealthy in a way the client could never observe.

---

## What gets stored

### Local files (eligible events in `all` or `disk-only`)

```
<base_path>/<project_slug>/sessions/<session_id>/context-intelligence/
├── events.jsonl    ← one JSON line per event, each tagged with workspace
└── metadata.json   ← session lifecycle record, also tagged with workspace
```

`events.jsonl` record schema — fields in order:

```
event      string   — event name, e.g. "session:start", "tool:call"
workspace  string   — isolation scope (empty string if not configured)
timestamp  string   — ISO 8601 timestamp from event data
data       object   — full sanitized event payload
```

`metadata.json` schema:

```
format      string   — always "context-intelligence"
version     string   — always "1.0.0"
session_id  string
workspace   string   — same value as in events.jsonl
parent_id   string   — empty if root session
started_at  string
status      string   — "running" → "completed" / "failed"
ended_at    string   — set on finalisation
working_dir string
```

Optional fields (present only when set): `agent_name`, `parallel_group_id`, `recipe_name`, `recipe_step`.

### Explicit local raw-payload pruning

`context_intelligence.prune` is an offline Python library. The optional Click CLI
is a separately installed wrapper, not a mounted agent tool or automatic hook policy:

```bash
uv tool install "git+https://github.com/microsoft/amplifier-bundle-context-intelligence@main#subdirectory=modules/tool-context-intelligence-prune"

# Preview requests whose event timestamp is strictly older than two weeks:
context-intelligence-prune ~/.amplifier/projects --older-than 14d

# Apply only to old, released root sessions with matching existing execution locks:
context-intelligence-prune ~/.amplifier/projects --older-than 14d --inactive-only --apply
```

`amplifier-event-prune` is an alias. No backups are made unless `--backup` is supplied.
`--before` accepts an exclusive timezone-aware ISO8601 cutoff instead of `--older-than`;
without either option, all selected records qualify regardless of timestamp.
With an age filter, missing, invalid, or conflicting timestamps are retained and
reported, with a nonzero exit code.
Timestamp agreement retains all fractional digits, including nanoseconds.
Calendar ISO8601 timestamps with seconds and whole-minute UTC offsets are
recognized; other spellings are retained rather than guessing their precision.
The default removes **only direct `data.raw` on `llm:request`**, retaining every
event, usage/cost fields, nested extension fields, raw responses, and `$blob_ref`
objects. Native CI 1.0.0 and hooks-logging `amplifier.log` 1.0.0 are supported;
explicit unknown formats/versions and malformed files fail closed. Unchanged
lines retain their original bytes; rewritten lines preserve exact JSON number
tokens. `transcript.jsonl` and prompt transcript events are not changed.
`--include-responses` is separately destructive: raw responses can be required
for later graph-based assistant-content reconstruction.

**Pruning may discard the only raw copy. No recovery ledger entry does not mean
uploaded.** This utility neither contacts nor verifies a destination. The durable
`events.jsonl.prune-receipt.json` fence is published and directory-synced *before*
source replacement. Its `prepared` state is not proof of a completed replacement:
compare the retained expected hash with the source after interruption.
Every present receipt, even invalid or interrupted, makes this revision's upload
and recovery tools refuse the **entire** capture before reading/delivery. Removing
`data.raw` changes upload identity; no deduplication or partial replay is promised.
Do not delete the receipt to bypass refusal or copy bare pruned logs into upload.
Older/uncoordinated consumers cannot enforce this protocol; stop them first.

Apply requires `--inactive-only` or a truthful `--writers-stopped` assertion.
Inactive-only holds an existing matching Foundation root execution lock for the
entire transaction and skips live, recent, child, legacy, foreign, and ambiguous
sessions. It protects cooperating current hosts, **not arbitrary appenders**.
Age, a terminal status, or an empty open-file snapshot alone cannot exclude a writer;
an ignored advisory lock plus atomic rename can still lose concurrent appends.
The minimum inactivity interval is `max(--min-idle, 14d, event cutoff age)`.
For other logs, stop **all** writers before asserting `--writers-stopped`; the
default one-hour mtime guard is only an additional filter, and `--min-idle 0s`
disables that filter, not the stopped-writer requirement.

Prune, upload, and recovery share stable, nonblocking `.maintenance.lock` sidecars.
Contention skips/refuses rather than waits. Pruning fences the capture before
inventorying recovery jobs, then checks one existing job lock and SQLite ledger
at a time. Each ledger connection closes before its job lock is released; checked
file identities remain subject to rechecks through commit. Recovery holds its
job lock through publication or discard of staged scan results, so a scan that
preceded the capture fence still causes pruning to refuse. Later scans cannot
acquire the shared capture lock while pruning holds its exclusive fence.
The matching Foundation execution lock stays held through replacement.
All acquisitions are nonblocking, so contention releases/refuses rather than
deadlocking. Upload holds one capture at a time through its count/read/delivery,
not all selected captures.
Recovery inventory checks both the CLI's standard
`~/.local/state/context-intelligence/recovery` and the configured global
`recovery_state_root`, plus explicit roots. Every source registered in a supported
recovery V2 ledger is skipped, regardless of delivery state; no byte-offset/cursor
is reset.
The sole exception is an explicit, exact-job abandonment recorded by the matching
[`context-intelligence-recover --retire-job`](modules/tool-context-intelligence-recover/README.md#permanently-abandon-one-catch-up-job)
command after retiring that job's producer/launchers. This preserves its rows and
unknown outcomes and prevents current clients resuming it. It releases only that
job's exclusion, not another job's registration or any writer/age/replay guard.
Supply every custom state root with repeated `--recovery-state-dir PATH`.
Unknown, busy, or unreadable state refuses pruning; absent standard state does not
prove delivery. Stop independent uncoordinated readers/recovery processes too.
The adapter recognizes both historical path-bearing V2 jobs and source-capability
pathless V2 jobs. Pathless membership uses the producer's absolute-path hash and
conservatively checks native session/workspace identity too. All job states remain
excluded, including accepted and quarantined sources.

`recovery-source-enrollments.sqlite3` is a separate anti-reenrollment authority,
not a delivery checkpoint. Its fixed filename **and** supported schema are validated
read-only; enrollment itself neither permits nor excludes pruning. Unknown, corrupt,
obsolete content-keyed, or unsafe authority files refuse. The adapter never constructs
the producer's mutating registry class, reads raw capabilities, resets cursors, or
migrates SQLite schemas. SQLite may maintain WAL shared-memory reader marks; this is
not a promise that every `-shm` byte remains unchanged. Malformed or unreadable
global settings, invalid authority paths, and unavailable placeholder expansions
refuse pruning rather than silently selecting the default. Existing settings
require PyYAML for strict validation; the standalone pruner installs `PyYAML>=6.0`
as a runtime dependency. Lean library-only environments must supply it themselves:
its absence still refuses rather than using the forgiving parser fallback.
Absent or unconfigured settings use the standard root;
explicit roots must exist. Include all custom job roots explicitly.
This format compatibility does not upgrade older consumers: install coordinated
upload/recovery clients before using the pruner alongside source-capability recovery.
Files/ancestors must not be symlinks; this is a cooperative trusted-directory
protocol, not protection against a hostile directory owner.
This POSIX protocol requires capture directories writable by the current user
and current-user-owned maintenance sidecars, even for readers. Read-only mounts
and foreign-owned locks fail closed; there is no uncoordinated read fallback.

Transactions are per-file, not per-tree. Rewrites need temporary space up to the
rewritten file size, and memory scales with the largest event, not the whole log.
If guard cleanup fails after replacement, the result retains its committed
file/payload/byte counts and reports a warning with a nonzero exit code; the
replacement is not undone.
Preview leaves event content unchanged but can create stable lock sidecars.
Receipts consume a small amount of space; reported bytes are source logical-byte
reductions, not measured filesystem reclamation. Backups retain original raw data
and defeat net space recovery. Remote graphs/blobs and their retention are unchanged.

Python callers use the same safety/orchestration path without importing Click:

```python
from pathlib import Path
from context_intelligence.prune import PruneRequest, PruneSummary, iter_prune_tree

request = PruneRequest.from_options(Path("/captures"), older_than="14d")
summary = PruneSummary()
for result in iter_prune_tree(request):
    summary.add(result)
    print(result.status, result.path, result.bytes_saved)
print(summary.to_dict())
```

#### Historical capture optimization API

`context_intelligence.optimize` exposes `preview(path, session_id=...)`,
`stage(path, new_operation_dir, session_id=..., media=owner,
writers_stopped=True, ...)`, and `apply`/`resume(operation_dir, media=owner,
writers_stopped=True, ...)`. This is an explicit owner API, not a scheduled
conversion, runtime hook, or automatic upgrade. Each file has independent state;
there is no false whole-session/corpus atomicity.

The CI adapter visits known structured Core PNG/JPEG image blocks in tool results
and canonical raw message content. Its disk-backed span reader handles enormous
single JSONL records and escaped strings without loading an entire line. It
copies non-target spans, preserving opaque numeric spellings and unknown fields.
Arbitrary JSON-looking tool/raw strings are protected: current loop producers do
not establish that those strings are serialized rich-content envelopes. Streaming
string decoding is not authority to promote arbitrary text or vendor formats.

The injected `ImageOwner` owns actual pixel validation, original provenance/expiry,
private diagnostic storage, reference-only replacement and reader compatibility.
CI never imports Foundation/app code, manufactures acceptance from a digest,
hydrates pixels for history/search, or calls historical ingestion. Unknown source
policy must refuse; original screenshot TTL must never renew on conversion.
Qualify the actual owner implementation before enabling a host conversion.

For a multi-image original, `capture_group_sources` in
`context_intelligence.optimize.capture` supplies a bounded
`group_sources_for(snapshot, original)` callback to the injected group owner.
Its open descriptor and `source_sha256` must identify the exact fenced original
generation. The host supplies the same explicit `origin_for(snapshot)` policy to
both adapters, plus `complete_group_for(snapshot, original)` attesting the
**complete original group**, not merely all images visible in that capture.
Equal original provenance selects known structured images across records in
source-position order; no call identity, expiry, echo deduplication or missing
group membership is inferred. Unknown policy or unsupported members refuse.
The callback is valid only inside its outer context and yields one decoded
temporary stream at a time; consumers must exhaust each group within its context.
Publication of a complete group does not acknowledge all its members as installed:
the diagnostic checkpoint verifier must join each selected reference to its exact
installed position and acknowledge only that verified reachability.

`context_intelligence.optimize.positions.capture_image_verifier` provides that
CI-format position lookup without a host-owned JSON parser. Its context borrows
the original and installed **seekable binary streams**, with `session_id`,
`source_sha256`, `installed_sha256` and optional `poll`. The returned
`read_selected(exact_original_snapshot)` admits only an original canonical image
position and returns `{status, value, path}`; `value` is bounded to16KiB and
`path` contains structural string keys/integer indices. JSON null is **present**.
`absent` means only that the whole addressed raw direction field was removed;
it is not proof of expiry. Missing tool slots, changed record identities, array
cardinality or canonical roles refuse. The caller must still join the actual
diagnostic reference to its selected manifest, maps, media closure and policy.
An unchanged inline image is not a committed reference. These source-format
checks neither establish original provenance nor authorize historical upload.

The callable is a `CaptureImageVerifier`. For multiple selected manifest rows,
`with read_selected.read_many(exact_original_snapshots) as results:` yields a
single-pass iterator of the same strict, bounded results in input order (including
duplicates). It reuses the outer two disk indexes and hashes both descriptors once
at batch entry and once at normal batch exit after **full iterator exhaustion**,
not per row; the outer context's normal final hash checks remain. Results are
**provisional** until **both the batch and outer verifier contexts exit normally
with their final checks successful**. Under its existing stopped/flush and FD/path
custody the host must spool bounded facts and complete its own final proof checks
before **any ACK**; it must not ACK inside either context. A caught
iteration failure, early normal exit, or iterator `close()` refuses the batch.
Saved iterators cannot be used after batch/outer closure. Single lookups, nested
batches and recursive iteration cannot reenter an active operation, including
through `poll` or input-iterable callbacks. Empty input is valid only after it is
exhausted and the final checks pass; it grants no expiry/ACK authority. No extra
capture lock, owner import, receipt authority or group reachability is added.
One verifier and its contexts/iterators belong to one thread. The same-thread
nonreentrancy checks are not a thread-safety guarantee. Generation hashes do not
replace stopped-writer custody or prove that a concurrent writer did not modify
and restore bytes between checks. Finite memory/throughput samples are not fleet
or asymptotic-performance guarantees.

Do not wrap stage/apply in another CI capture maintenance lock: it is
nonreentrant, and each guarded operation owns that lock/recovery check itself.
The host's real stopped-writer/flush boundary and exact original stream must
span its conversion/checkpoint lifetime. Resume obtains the verified saved
original generation, not a newly opened converted pathname. Separate stages
recheck source identities and refuse intervening drift rather than claiming
one atomic session-wide transaction.

Stage preserves an exact original generation, candidate, paged asset manifest and
old/new record-address mapping in a private sibling operation directory. Apply
requires explicit stopped writers, existing capture/recovery guards and unchanged
source/metadata. Assets are published/fsynced first, then a durable replacement
intent precedes per-file replacement and readback. Resume reconciles saved hashes
and journal states instead of repeating an unknown rename. Recovery originals are
retained; `reclaimed_bytes` remains zero while those originals exist. Conversion,
asset/reference/journal bytes and actual filesystem reclamation are distinct.
POSIX durability is the qualified platform scope; no Windows parity is inferred.

The permanent capture fence continues to deny network upload/recovery of converted
history. Host indexes must update existing IDs and delivery state in place from
the exact mapping, under their own maintenance fence; they may not delete/re-enroll
records to manufacture a clean state. Ordinary native text projection remains
reference-only and does not treat a media label/digest as evidence of seeing pixels.

#### Explicit diagnostic sidecar owner API

The Python API has a separate, opt-in `Policy(diagnostic_sidecars=True)`.
It recognizes only direct `raw`/`raw_request` on `llm:request`, and, when
`include_responses=True`, direct `raw`/`raw_response` on `llm:response`.
`response_cutoff` selects a separate response age and requires response opt-in.
The manual CLI and saved schedules do not silently enable this extension or
change an installed request-only policy.

The only recognized sidecar convention is
`data.provider_payloads.<raw|raw_request|raw_response>` with `sha256`, `bytes`,
`redacted`, `truncated`, and optional `limit_chars`, bound to **that exact
`events.jsonl` parent** and `provider-payloads/<sha256>.json`.
This is not `$blob_ref`, a media-session ref, or an invitation to traverse
arbitrary similarly named JSON. All references in that owner must qualify.
Recent, undated, response-protected, malformed, unknown, size-conflicting and
generic-blob references pin assets. Unknown coverage protects the whole owner;
known neighboring transcript, backup and recovery consumers also pin reclamation.
No-reference assets are never automatically classified as orphans.

Use the public `PruneRequest`/`prune_file` safety path, not storage internals.
The same maintenance, recovery, execution, writer and inactivity guards remain.
The adapter validates type, links, owner, digest, size and unchanged source.
Reference metadata expires durably **before** unlink, with an explicit
`data.provider_payloads_expired.<field>` marker:
`{v:1,sha256,bytes,expired_at:<UTC timestamp>,reason:"retention"}`.
Readers must recognize this exact marker; absence alone does not mean expired.

An immutable `.diagnostic-retention-UUID.sqlite3` manifest is synced before
replacement and bound by SHA-256 in the deny-replay receipt. Its
`record_map(ordinal,old_offset,old_bytes,old_sha256,new_offset,new_bytes,new_sha256)`
maps **every physical line**, including blanks and line endings, without event
bodies. An owning host must qualify its maintenance/index handoff to preserve
record IDs and deliveries rather than deleting/re-enrolling history. This library
does not authorize historical ingestion or network backfill.

`FileResult` separates event `bytes_saved`, asset files/bytes **planned**, and
asset files/bytes actually **unlinked**. Manifests and journals add storage;
logical counts are not observed filesystem reclamation. Post-replacement failure
retains committed event accounting with incomplete/unknown asset durability.
Crashes may leak extra bytes, never justify automatic replay or clearing fences.

For an explicitly selected image-extraction **then** raw-expiry operation, the
offline public request can set `verified_optimize=Path(<operation-directory>)`.
This narrowly accepts only the exact verified Optimize journal, permanent fence,
candidate source hash, metadata identity, original, asset manifest and record map.
It requires `diagnostic_sidecars=True` and `writers_stopped=True`, not inactive
or repeat scheduling. It does not accept an arbitrary preexisting prune receipt.

The permanent fence remains byte-identical. Before the second per-file rewrite,
an exclusive generation-bound attempt receipt is synced beside the source.
`optimize_retention_receipt(path, fence_sha256)` returns that public receipt path,
using SHA-256 of the exact permanent fence bytes. A stale operation-directory copy
cannot evade this source-bound attempt; any existing attempt requires
reconciliation, not replay. The second `FileResult.diagnostic_manifest` maps
post-extraction to post-expiry bytes for the owning index's next in-place update.
These are two recoverable stages, not one falsely atomic cross-file operation.

The exact original recovery generation is still a consumer: its diagnostic
assets remain held, reported in `asset_files_held_recovery` and
`asset_bytes_held_recovery`, not planned or actual reclamation. Newly extracted
assets made unreachable by selected raw expiry are likewise not automatically
deleted. Zero physical savings during protected recovery is an honest result,
not permission to discard original generations or repair unknown outcomes.

#### Opt-in nightly local retention (Linux)

The same CLI package also installs `context-intelligence-prune-schedule`.
Scheduling, configuration, and execution live in the reusable
`context_intelligence.prune.schedule` and `.scheduled` libraries; Click only
parses options, renders JSON, and sets the exit code. No model, server, or
credentials are required by this local job.

Prerequisites: Linux with a working systemd user manager, and `uv` plus Python
3.11+ for the documented installation. Install the standalone prune CLI
separately; adding the bundle alone does not install it. For an unmerged revision,
pin both the CLI and shared library to that revision as described below; `main`
does not include unmerged changes.

```bash
# First installation saves the applying policy with the timer disabled:
# 02:00 local time, payloads older than 60d, sessions inactive at least 7d.
context-intelligence-prune-schedule install
# Preview once; this does not change the saved applying policy.
context-intelligence-prune-schedule run --dry-run
# After reviewing the preview, enable future applying runs.
context-intelligence-prune-schedule enable
context-intelligence-prune-schedule status

# Reconfigure owned units. Unspecified options reset to their defaults.
context-intelligence-prune-schedule install --at 01:30 --older-than 14d \
  --min-inactive 7d --root ~/.amplifier/projects --enable

context-intelligence-prune-schedule disable
context-intelligence-prune-schedule uninstall
```

Use a **dedicated, pinned pruner installation**, not Amplifier's shared Python
environment: the service saves the absolute installed interpreter path, so keep
that runtime installed. When testing an unmerged commit, pin both the CLI and its
shared library to that same commit using `uv tool install --overrides`; the CLI's
published dependency follows the repository's `main`. Install this module
separately from Amplifier itself.
The user systemd manager must be available. A lingering user manager is needed
for execution while logged out; this command does not enable linger or install
system software.

Upgrading the package does not rewrite an existing saved configuration. To change
an existing policy, rerun `install` with the desired options; unspecified options
reset to their defaults.

The default configuration is
`~/.config/context-intelligence/local-prune/config.json`. `--config PATH` selects
another policy path; it must not overlap the installation manifest, run/success
reports, admission lock, or selected service/timer files (including path aliases
and ancestor/descendant overlaps). `--name context-intelligence-local-prune-test`
selects distinct test units. Configurable parameters include the daily `--at`
time, root, ownership state root, repeated custom recovery roots, payload age,
minimum inactivity, mtime guard, maximum runtime, and preview-only mode. Options
are validated before publication. Management and execution share a stable,
nonblocking admission lock. A busy run is reported as `skipped_busy`; management
refuses rather than stopping a transaction. Foreign or modified unit files are
not overwritten. Reconfiguration preserves the timer's prior enabled/active state
unless `--enable` or `--disable` is explicit. A failed or unknown prior timer-state
query refuses the update without changing prior files or timer state, even with
an explicit enable/disable choice. Interrupted installation/removal
retains an ownership manifest so missing files can be repaired without accepting
modified surviving units; ordinary update failure restores the prior files and
timer state.

Installation saves any distinct resolved configured recovery authority as a
required recovery root; reinstalling refreshes that saved policy. Pruning still
checks current global settings as well as the saved root. An unavailable
`${VAR:}` expansion refuses headless pruning with a nonzero exit even with a saved
root; use a literal authority or a usable nonempty default for reproducible
resolution. If current settings resolve elsewhere, both locations remain checked.

**This is conditional retention, not a sixty-day cap on every log.** The job
removes direct request `data.raw` older than `older_than` only from otherwise
eligible sessions idle for at least `min_inactive`. It retains active, child,
legacy, foreign, lock-held, recovery-registered, and ambiguous sessions regardless
of payload age. The scheduled path never asserts stopped writers, removes raw
responses, or creates raw backups. Inactivity must be at least one day and at
least the mtime guard. Scheduled defaults are sixty days for payload age and seven
days for inactivity; the unchanged manual CLI retains its coupled
`max(14d, min-idle, cutoff age)` rule. Python callers can
explicitly set `PruneRequest.min_inactive` to select a separate inactivity
boundary; leaving it `None` preserves the legacy rule.

Nightly runs explicitly enable repeat pruning under the same writer and recovery
guards. **Every event remains; no event or session is deleted.** A permanent base
`events.jsonl.prune-receipt.json` still denies upload/recovery of the entire
capture. Repeat transactions leave that fence byte-identical and publish separate
immutable `events.jsonl.prune-attempt-UUID.json` records before replacing current
content. A prepared receipt never proves a prior replacement completed.
Unrecognized fences fail closed; no receipt is removed to permit replay.
Unchanged marked captures remain visible in the run's fenced/unconfirmed counts.
Preserved file mtimes mean maintenance does not itself restart the inactivity
clock. Genuine session resumption does: new data is pruned only after that session
becomes eligible again.

The timer is opt-in, user-scoped, and does not restart ingestion or other sessions.
It uses machine local time, with no missed-run catch-up, randomized delay, or
automatic retry. A nonexistent 02:00 during a daylight-saving transition can skip
a run. Status distinguishes saved configuration, enabled/active timer state,
next trigger, service result, and the latest bounded JSON run receipt. Results
include effective policy, cutoff, counts, fixed refusal categories, and timestamps
without raw payloads. Zero exit can mean completion, preview, or a busy skip,
not necessarily bytes reclaimed. Disabled timers do not cancel a running job.
Uninstall retains configuration, stable locks, and last-run evidence.
Each run additionally reserves private, immutable
`runs/<run_id>/{started,result}.json` evidence so the next `last-run.json`
overwrite does not erase attribution. A started receipt alone means interrupted
or unknown, not resumable success. Run reports retain status-by-reason counts and
at most 32 sanitized error rows within an 8 KiB aggregate detail budget, plus an
exact omitted count. Rows contain ordinal, lexical path SHA-256, status and fixed
code; unavailable phase/errno are explicit `null`, never extracted from private
exception text. Held-byte observations use only regular single-link source
`lstat` sizes, with unknown coverage explicit. They are neither reclaimable-byte
estimates nor sidecar accounting. Guard skips, genuine errors, partial state and
nonzero exit semantics are unchanged. New reporting cannot reconstruct detailed
causes already discarded by an older scheduler.
The runtime limit is cooperative: it is checked between records, files, and
before commitment. Parsing one large record or blocked filesystem I/O can delay
that check. The systemd service supplies a separate outer termination budget.
Status also reports linger availability and the age of the last successful run;
the job does not enable lingering itself.

### Server-side graph (when server configured)

All graph building, Neo4j writes, and blob management happen in the CI server.
See [`context/graph-model-reference.md`](context/graph-model-reference.md) for the Neo4j graph model.

---

## Agents

| Agent | Available | Tools | Role |
|-------|-----------|-------|------|
| `graph-analyst` | Always | `graph_query`, `blob_read`, `tool-filesystem`, `tool-bash`, `tool-skills` | Primary entry point — graph-powered analysis via Cypher across all three data layers, blob resolution, automatic fallback |
| `session-navigator` | Always (via delegation) | `session_transcript`, `tool-filesystem`, `tool-search`, `tool-bash`, `tool-skills` | Native transcript owner and local fallback — bounded transcript replay and safe JSONL navigation; invoked by graph-analyst |
| `context-intelligence-design-facilitator` | `/context-intelligence` mode only | `tool-skills` | Design guide — domain elicitation and component design facilitation for building new context intelligence-aware tooling |

**Delegation chain:** External callers always invoke `graph-analyst`. If the server is unreachable or the workspace contains 0 sessions, it delegates to `session-navigator`, which navigates local JSONL files using safe extraction patterns. `session-navigator` is never invoked directly.

The `context-intelligence-design-facilitator` is a conversational design guide available only when the `/context-intelligence` mode is active. It asks questions to understand the user's domain, maps that domain to context intelligence data layers, and helps design the right Amplifier component shape (skill, agent, recipe, CLI, etc.) for the investigation findings. It delegates investigation to `graph-analyst` and component authoring mechanics to ecosystem experts (`foundation:foundation-expert`, `recipes:recipe-author`).

See [`context/safe-extraction-patterns.md`](context/safe-extraction-patterns.md) for JSONL navigation patterns.

---

## Context Intelligence Design Mode

Activate with `/context-intelligence` (or `/mode context-intelligence`).

The design mode is an opt-in workspace for building new context intelligence-aware Amplifier components and standalone tools. It adds the `context-intelligence-design-facilitator` agent on top of the always-active bundle capabilities — nothing existing is removed or hidden.

### What it does

The mode supports an investigate → design → produce lifecycle:

1. **Investigate** — use `graph-analyst` (graph-powered, all three data layers) and `session-navigator` (local JSONL fallback) to understand what context intelligence can already observe about the target runtime
2. **Design** — the facilitator asks domain questions (what events does the runtime emit? what behaviors are invisible today? what would be valuable to observe?), maps findings to data layers, and recommends the right output shape
3. **Produce** — create reusable components: skills, context files, agents, recipes, docs, agent tool modules, or standalone CLI tools

### Tool policies in the mode

| Tool | Policy |
|------|--------|
| `graph_query`, `blob_read`, `read_file`, `glob`, `grep` | Safe — always allowed |
| `write_file`, `edit_file` | Warn — first call blocked with a reminder; retry proceeds |
| `bash` | Blocked — the mode processes potentially untrusted session data |

### What the mode produces

The output shape depends on the user's needs. Anything produced is **vendored into the consuming project** — not shipped in this bundle. The consuming project owns updates when the context intelligence schema changes.

| Shape | When to use |
|-------|-------------|
| Skill | Reusable Cypher query pattern or JSONL extraction pattern |
| Context file | Domain-specific awareness injected into project agents |
| Agent | Specialist that investigates a specific runtime |
| Recipe | Repeatable multi-step investigation or analysis workflow |
| CLI tool | Standalone investigation utility outside Amplifier sessions |
| Agent tool module | Production Amplifier tool wrapping a verified pattern |
| Docs | Captured forensic findings, query guides, schema notes |

### Accumulating project context

Save investigation findings to `.amplifier/context-intelligence/` in your project. The mode auto-scans `.md` files there (up to 50KB) on entry, making accumulated project-specific knowledge available across sessions.

See [`context/dual-path-library-template.md`](context/dual-path-library-template.md) for the library template that every generated tool should follow, and [`context/jsonl-event-schema.md`](context/jsonl-event-schema.md) for the events.jsonl schema contract.

---

## Repository structure

```
amplifier-bundle-context-intelligence/
├── bundle.md                           ← root bundle definition
├── bundle.dot / bundle.png             ← generated bundle structure diagram
├── behaviors/                          ← composable layered behaviors (compose what you need)
│   ├── context-intelligence-navigation.yaml  ← Layer 1: session-navigator + transcript recall
│   ├── context-intelligence-analysis.yaml    ← Layer 2: + graph-analyst + query tools (⊃ navigation)
│   ├── context-intelligence-design.yaml      ← Layer 3: + design mode (⊃ analysis)
│   ├── context-intelligence-logging.yaml     ← orthogonal: telemetry hook only
│   └── context-intelligence.yaml             ← umbrella: design + logging (full drop-in)
├── modes/
│   └── context-intelligence.md  ← design-time mode
├── agents/
│   ├── graph-analyst.md  ← primary entry point agent
│   ├── session-navigator.md      ← local fallback agent
│   └── context-intelligence-design-facilitator.md  ← design guide agent (mode only)
├── context/
│   ├── event-schema.md                 ← all 51+ Amplifier events
│   ├── graph-model-reference.md        ← Neo4j graph model for Cypher queries
│   ├── safe-extraction-patterns.md     ← JSONL navigation patterns
│   ├── config-resolution.dot           ← HookConfigResolver fallback chain diagram
│   ├── session-disk-layout.dot         ← on-disk session directory structure
│   ├── delegation-strategy.dot         ← graph-analyst → session-navigator delegation logic
│   ├── agents/
│   │   └── session-storage-knowledge.md
│   ├── dual-path-library-template.md      ← copy-paste library template for dual-path tools
│   └── jsonl-event-schema.md               ← events.jsonl schema contract
├── modules/
│   ├── hook-context-intelligence/      ← the Python hook module — PURE TELEMETRY
│   ├── tool-context-intelligence-query/ ← graph_query + blob_read + whoami tools
│   │   └── amplifier_module_tool_context_intelligence_query/
│   │       ├── graph_query_tool.py     ← Cypher query tool
│   │       └── blob_read_tool.py       ← ci-blob:// resolution tool
│   ├── tool-context-intelligence-transcript/ ← session_transcript tool
│   └── tool-context-intelligence-upload/ ← standalone CLI, not an in-session tool — see its README to install
├── docs/
│   ├── context-intelligence-exploration-guide.md   ← what to explore and how to test
│   ├── dispatch-circuit-breaker.dot    ← dispatch flow and circuit breaker state machine
│   └── logging-handler-flow.dot        ← thin forwarder architecture
├── skills/
│   ├── context-intelligence-graph-query/  ← vendored statically (real body + no-server block)
│   │   └── blob-reading.md                ← level-3 reference: ci-blob:// resolution
│   ├── context-intelligence-session-navigation/
│   └── …                               ← additional graph/design skills
└── tests/
```

---

## Development

```bash
# Module tests
cd modules/hook-context-intelligence
uv sync
uv run pytest tests/ -q

# Bundle-level tests
uv run pytest ../../tests/ -q

# YAML validation — requires pyyaml (not installed by default in the bundle virtualenv)
# Install pyyaml first if the command fails with "No module named 'yaml'":
#   uv pip install pyyaml
uv run python -c "
import yaml; from pathlib import Path
data = yaml.safe_load(Path('behaviors/context-intelligence.yaml').read_text())
[print(f'  - {t[\"module\"]}') for t in data.get('tools', [])]
[print(f'  - {h[\"module\"]}') for h in data.get('hooks', [])]
print('YAML validates OK')
"
```

---

## Related

- [amplifier-context-intelligence](https://github.com/microsoft/amplifier-context-intelligence) — the CI server (Neo4j + blob storage + dashboard)
- [amplifier-app-cli](https://github.com/microsoft/amplifier-app-cli) — CLI that sends `project_slug` used for workspace resolution
- [amplifier](https://github.com/microsoft/amplifier) — the Amplifier framework
- [`context-intelligence-upload`](modules/tool-context-intelligence-upload/README.md#installation) — standalone CLI to replay `events.jsonl` sessions to the CI server; install it with `uv tool install "amplifier-module-tool-context-intelligence-upload @ git+https://github.com/microsoft/amplifier-bundle-context-intelligence@main#subdirectory=modules/tool-context-intelligence-upload"`


## Contributing

> [!NOTE]
> This project is not currently accepting external contributions, but we're actively working toward opening this up. We value community input and look forward to collaborating in the future. For now, feel free to fork and experiment!

Most contributions require you to agree to a
Contributor License Agreement (CLA) declaring that you have the right to, and actually do, grant us
the rights to use your contribution. For details, visit [Contributor License Agreements](https://cla.opensource.microsoft.com).

When you submit a pull request, a CLA bot will automatically determine whether you need to provide
a CLA and decorate the PR appropriately (e.g., status check, comment). Simply follow the instructions
provided by the bot. You will only need to do this once across all repos using our CLA.

This project has adopted the [Microsoft Open Source Code of Conduct](https://opensource.microsoft.com/codeofconduct/).
For more information see the [Code of Conduct FAQ](https://opensource.microsoft.com/codeofconduct/faq/) or
contact [opencode@microsoft.com](mailto:opencode@microsoft.com) with any additional questions or comments.

## Trademarks

This project may contain trademarks or logos for projects, products, or services. Authorized use of Microsoft
trademarks or logos is subject to and must follow
[Microsoft's Trademark & Brand Guidelines](https://www.microsoft.com/legal/intellectualproperty/trademarks/usage/general).
Use of Microsoft trademarks or logos in modified versions of this project must not cause confusion or imply Microsoft sponsorship.
Any use of third-party trademarks or logos are subject to those third-party's policies.
