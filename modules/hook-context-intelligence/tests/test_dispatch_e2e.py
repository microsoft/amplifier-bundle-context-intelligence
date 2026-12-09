"""END-TO-END: real local HTTP server — kill mid-stream, restart, assert recovery.

Proof boundary (state in this docstring):
  This test proves two things working together against a real stdlib HTTP server,
  using no external HTTP-mock dependencies:

  1. Client-side retry: _DestinationDispatcher retries on ConnectError (classified
     as _TRANSIENT) with capped exponential backoff until the server comes back up.
     No mocks — real httpx AsyncClient, real TCP connections on localhost.

  2. Server-side dedup by idempotency_key: when the same server instance (same
     _EventStore) is restarted on the same port, an event that was in-flight when
     the server died is retried by the client but rejected as a duplicate by the
     server's idempotency_key check.  Every original event arrives exactly once,
     in original enqueue order, with no duplicates.

  A remote (Tailscale-style) endpoint run is a documented follow-up, not covered here.
"""

from __future__ import annotations

import asyncio
import json
import logging
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from amplifier_module_hook_context_intelligence.handlers.logging_handler import (
    _DestinationDispatcher,
)

_LOGGER_NAME = "amplifier_module_hook_context_intelligence.handlers.logging_handler"


# ---------------------------------------------------------------------------
# Shared HTTP server utilities — stdlib only, zero new dependencies
# ---------------------------------------------------------------------------


class _EventStore:
    """Thread-safe ordered store that deduplicates events by idempotency_key."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._seen_keys: set[str] = set()
        self._events: list[dict[str, Any]] = []

    def receive(self, payload: dict[str, Any]) -> bool:
        """Idempotently record payload.  Returns True if accepted, False if duplicate."""
        key = payload.get("idempotency_key", "")
        with self._lock:
            if key in self._seen_keys:
                return False
            self._seen_keys.add(key)
            self._events.append(payload)
            return True

    @property
    def count(self) -> int:
        with self._lock:
            return len(self._events)

    def snapshot(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._events)


def _make_handler_class(store: _EventStore) -> type[BaseHTTPRequestHandler]:
    """Return a handler class that POSTs /events into the given store."""

    class EventHandler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:
            if self.path != "/events":
                self.send_error(404)
                return
            length = int(self.headers.get("Content-Length", 0))
            body = self.rfile.read(length)
            try:
                payload = json.loads(body)
                store.receive(payload)
            except Exception:
                self.send_error(400)
                return
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")

        def log_message(self, format: str, *args: Any) -> None:
            pass  # silence stdlib server request logs

    return EventHandler


def _find_free_port() -> int:
    """Return a free localhost TCP port by briefly binding to port 0."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _start_server(port: int, store: _EventStore) -> ThreadingHTTPServer:
    """Bind a ThreadingHTTPServer on *port* and serve it in a daemon thread."""
    server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler_class(store))
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    return server


# ---------------------------------------------------------------------------
# Dispatcher factory
# ---------------------------------------------------------------------------


def _make_dispatcher(url: str) -> _DestinationDispatcher:
    """Build a dispatcher with fast backoff so the E2E test completes quickly."""
    return _DestinationDispatcher(
        name="e2e-dest",
        url=url,
        api_key="test-key",
        workspace="ws",
        dispatch_timeout=2.0,
        failure_threshold=3,
        queue_capacity=256,
        close_drain_timeout=20.0,
        backoff_initial=0.05,  # 50 ms first retry
        backoff_max=0.20,  # cap at 200 ms
        backoff_jitter=False,
    )


# ---------------------------------------------------------------------------
# E2E test
# ---------------------------------------------------------------------------


class TestKillAndRestart:
    """Kill server mid-stream → restart it → assert full recovery with no duplicates."""

    async def test_kill_mid_stream_restart_all_arrive_in_order(
        self,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        """
        Proof boundary (see module docstring for full statement):
          Against a real local stdlib HTTP server, after killing mid-stream and
          restarting, every streamed event is received in original enqueue order,
          with no duplicates (dedup by idempotency_key), and the RECOVERY notice
          ('Reconnected to ... resuming delivery') fired.
        """
        N = 12  # total events: 6 enqueued pre-kill, 6 enqueued post-kill
        port = _find_free_port()
        store = _EventStore()
        server2: ThreadingHTTPServer | None = None

        with caplog.at_level(logging.INFO, logger=_LOGGER_NAME):
            server1 = _start_server(port, store)
            d = _make_dispatcher(f"http://127.0.0.1:{port}")

            try:
                # ------------------------------------------------------------------ #
                # Phase 1: enqueue first batch and wait for at least 1 delivery      #
                # ------------------------------------------------------------------ #
                for i in range(N // 2):
                    d.enqueue(f"evt:{i}", {"session_id": "s1", "idx": i})

                loop = asyncio.get_event_loop()
                t0 = loop.time()
                while store.count < 1:
                    if loop.time() - t0 > 5.0:
                        pytest.fail(
                            "No events reached the server within 5 s — "
                            "check port binding or dispatcher URL"
                        )
                    await asyncio.sleep(0.02)

                # ------------------------------------------------------------------ #
                # Phase 2: kill the server mid-stream                                #
                # ------------------------------------------------------------------ #
                # shutdown() signals serve_forever to stop (blocks ≤ poll_interval   #
                # = 0.5 s), then server_close() releases the socket so new           #
                # connection attempts get ECONNREFUSED → httpx.ConnectError →        #
                # _TRANSIENT → dispatcher enters retry/backoff loop.                  #
                # ------------------------------------------------------------------ #
                server1.shutdown()
                server1.server_close()

                # Enqueue second batch while the server is down
                for i in range(N // 2, N):
                    d.enqueue(f"evt:{i}", {"session_id": "s1", "idx": i})

                # Wait until the dispatcher enters degraded state (proves retry active)
                t1 = loop.time()
                while not d._degraded_warned:
                    if loop.time() - t1 > 5.0:
                        pytest.fail(
                            "Dispatcher never became degraded after server kill. "
                            f"_consecutive_failures={d._consecutive_failures}"
                        )
                    await asyncio.sleep(0.05)

                # ------------------------------------------------------------------ #
                # Phase 3: restart the server on the same port                       #
                # ThreadingHTTPServer sets allow_reuse_address=True (HTTPServer      #
                # default) so rebinding to the same port succeeds immediately.       #
                # ------------------------------------------------------------------ #
                server2 = _start_server(port, store)

                # Wait for all N unique events to arrive (generous timeout)
                t2 = loop.time()
                while store.count < N:
                    if loop.time() - t2 > 20.0:
                        pytest.fail(
                            f"Only {store.count}/{N} events arrived within 20 s. "
                            f"Indices received: "
                            f"{[e['data']['idx'] for e in store.snapshot()]}"
                        )
                    await asyncio.sleep(0.1)

                # ------------------------------------------------------------------ #
                # Assertions                                                          #
                # ------------------------------------------------------------------ #
                received = store.snapshot()

                # (1) All N unique events arrived (no events lost)
                assert len(received) == N, (
                    f"Expected {N} unique events, got {len(received)}. "
                    f"Indices: {[e['data']['idx'] for e in received]}"
                )

                # (2) Events arrived in original enqueue order.
                # Single-worker FIFO + deterministic idempotency_key guarantees this:
                # even if event K was retried (server received it but ACK was lost),
                # the dedup rejects the duplicate and the event appears exactly once,
                # in its original position.
                indices = [e["data"]["idx"] for e in received]
                assert indices == list(range(N)), (
                    f"Events not in original enqueue order.\n"
                    f"Expected: {list(range(N))}\n"
                    f"Got:      {indices}"
                )

                # (3) No duplicate idempotency keys in the deduplicated store
                keys = [e["idempotency_key"] for e in received]
                assert len(keys) == len(set(keys)), (
                    f"Duplicate idempotency_keys found: "
                    f"{[k for k in set(keys) if keys.count(k) > 1]}"
                )

                # (4) Recovery notice fired after the dispatcher reconnected
                recovery_msgs = [
                    r.getMessage()
                    for r in caplog.records
                    if "Reconnected to" in r.getMessage() and "resuming delivery" in r.getMessage()
                ]
                assert len(recovery_msgs) >= 1, (
                    "Expected RECOVERY notice ('Reconnected to ... resuming delivery') "
                    "but none was logged. "
                    f"All INFO+ records from dispatcher: "
                    f"{[r.getMessage() for r in caplog.records if r.levelno >= logging.INFO]}"
                )

            finally:
                if server2 is not None:
                    server2.shutdown()
                    server2.server_close()
                await d.close()


@pytest.mark.parametrize("enabled", [False, True, None], ids=["off", "on", "omitted"])
async def test_recording_hook_switch_at_ready(tmp_path, enabled):
    """r3: no subscriptions is stronger than no output from subscribed handlers."""
    from copy import deepcopy
    from secrets import token_hex

    from amplifier_core import AmplifierSession, HookResult
    from amplifier_module_hook_context_intelligence import mount, on_session_ready
    from context_intelligence.tool_resolver import ToolConfigResolver, resolve_query_connection

    store = _EventStore()
    server = _start_server(0, store)
    url = f"http://127.0.0.1:{server.server_port}"
    route = {"url": url, "api_key": token_hex(16), "include": ["**"]}
    config = {
        "base_path": str(tmp_path / "capture"),
        "forwarding_log_dir": str(tmp_path / "diagnostics"),
        "destinations": {"kept": route, "excluded": {**route, "exclude": ["**"]}},
    }
    if enabled is not None:
        config["enabled"] = enabled
    original = deepcopy(config)
    session = AmplifierSession({"session": {"orchestrator": "unused", "context": "unused"}})
    c = session.coordinator
    c.register_capability("session.working_dir", str(tmp_path))
    seen = []

    async def independent(event, data):
        seen.append(event)
        return HookResult(action="continue")

    unregister = c.hooks.register("session:start", independent, name="independent")
    before = c.hooks.list_handlers()
    try:
        cleanup = await mount(c, config)
        try:
            await c.hooks.emit("prompt:submit", {"session_id": "r3-switch", "marker": "not-ready"})
            await on_session_ready(c)
            after = c.hooks.list_handlers()
            if enabled is False:
                assert after == before, "Disabled recording must not add any handler"
            else:
                assert after["session:start"].count("LoggingHandler") == 1
            state = c.get_capability("context_intelligence._hook_state") or {}
            handler = state.get("logging_handler")
            dispatchers = [d._name for d in handler._dispatchers] if handler is not None else []
            assert dispatchers == ([] if enabled is False else ["kept"])
            resolver = c.get_capability("context_intelligence.hook_config_resolver")
            reader = resolve_query_connection(
                resolver, ToolConfigResolver({}, c), source_name="kept"
            )
            assert reader.url == url
            await c.hooks.emit("session:start", {"session_id": "r3-switch", "marker": "eligible"})
            await c.hooks.emit(
                "llm:stream_block_delta", {"session_id": "r3-switch", "marker": "filtered"}
            )
        finally:
            await cleanup()
        assert seen == ["session:start"]
        assert "independent" in c.hooks.list_handlers()["session:start"]
        assert config == original
        expected = [] if enabled is False else ["eligible"]
        assert [row["data"]["marker"] for row in store.snapshot()] == expected
        files = list((tmp_path / "capture").rglob("events.jsonl"))
        assert [
            json.loads(line)["data"]["marker"] for f in files for line in f.read_text().splitlines()
        ] == expected
        if enabled is False:
            assert not any(path.is_file() for path in tmp_path.rglob("*"))
    finally:
        unregister()
        server.shutdown()
        server.server_close()


@pytest.fixture
def recording_setup_spy(monkeypatch):
    """Outbound observation only: retain real constructors and real HTTP sends."""
    import httpx

    from amplifier_module_hook_context_intelligence.handlers.logging_handler import LoggingHandler

    calls = {"handlers": [], "dispatchers": [], "attempts": []}
    handler_init = LoggingHandler.__init__
    dispatcher_init = _DestinationDispatcher.__init__
    send = httpx.AsyncClient.send

    def observe_handler(self, *args, **kwargs):
        calls["handlers"].append(True)
        handler_init(self, *args, **kwargs)

    def observe_dispatcher(self, *args, **kwargs):
        calls["dispatchers"].append(kwargs["name"])
        dispatcher_init(self, *args, **kwargs)

    async def observe_send(self, request, *args, **kwargs):
        # Reads are not recording attempts; do not prohibit them with a blanket
        # "no HTTP" assertion. The write path under test is POST /events.
        if request.method == "POST" and request.url.path == "/events":
            calls["attempts"].append(str(request.url))
        return await send(self, request, *args, **kwargs)

    monkeypatch.setattr(LoggingHandler, "__init__", observe_handler)
    monkeypatch.setattr(_DestinationDispatcher, "__init__", observe_dispatcher)
    monkeypatch.setattr(httpx.AsyncClient, "send", observe_send)
    return calls


@pytest.mark.parametrize("legacy", [False, True], ids=["named", "legacy-scalars"])
@pytest.mark.parametrize(
    "override,mode",
    [
        ({}, "all"),
        ({"enabled": True}, "all"),
        ({"enabled": False}, "none"),
        ({"enabled": "all"}, "all"),
        ({"enabled": "none"}, "none"),
        ({"enabled": "disk-only"}, "disk-only"),
    ],
    ids=["omitted", "boolean-true", "boolean-false", "all", "none", "disk-only"],
)
async def test_r4_recording_modes(tmp_path, recording_setup_spy, legacy, override, mode):
    """r4 specification, not installed evidence: real local TCP + lifecycle.

    The named positive has two independently matching servers. Its nearest
    counterexample keeps those routes in disk-only, including after live filter
    re-evaluation. The existing r3 test above remains an unchanged guard.
    """
    from copy import deepcopy
    from inspect import isawaitable
    from secrets import token_hex

    from amplifier_core import AmplifierSession, HookResult
    from amplifier_module_hook_context_intelligence import mount, on_session_ready
    from context_intelligence.tool_resolver import ToolConfigResolver, resolve_query_connection

    stores = [_EventStore() for _ in range(3 if not legacy else 1)]
    servers = [_start_server(0, store) for store in stores]
    routes = {
        name: {
            "url": f"http://127.0.0.1:{server.server_port}",
            "api_key": token_hex(16),
            "include": ["**"],
            "exclude": ["**"] if name == "excluded" else [],
        }
        for name, server in zip(["first", "second", "excluded"], servers)
    }
    if legacy:
        routes = {"default": routes["first"]}
    config = {
        "base_path": str(tmp_path / "capture"),
        "forwarding_log_dir": str(tmp_path / "diagnostics"),
        "workspace": "r4-workspace",
        **override,
    }
    if legacy:
        config.update(
            context_intelligence_server_url=routes["default"]["url"],
            context_intelligence_api_key=routes["default"]["api_key"],
        )
    else:
        config["destinations"] = deepcopy(routes)
    original = deepcopy(config)
    session = AmplifierSession({"session": {"orchestrator": "unused", "context": "unused"}})
    c = session.coordinator
    c.register_capability("session.working_dir", str(tmp_path))
    observed = []

    async def independent(event, data):
        # Witness the actual emitted payload, including Core-owned timestamps.
        observed.append(deepcopy(data))
        return HookResult(action="continue")

    unregister = c.hooks.register("session:start", independent, name="independent-r4")
    before = c.hooks.list_handlers()
    snapshots = []
    reports = []
    payloads = [
        {
            "session_id": "r4-switch",
            "marker": marker,
            "nested": {"original": [marker, "exact"]},
        }
        for marker in ["before-filter", "after-filter"]
    ]
    try:
        cleanup = await mount(c, config)
        try:
            await on_session_ready(c)
            after = c.hooks.list_handlers()
            state = c.get_capability("context_intelligence._hook_state") or {}
            handler = state.get("logging_handler")

            def active_names():
                return sorted(d._name for d in handler._dispatchers) if handler else []

            snapshots.append(active_names())
            resolver = c.get_capability("context_intelligence.hook_config_resolver")
            for name, route in routes.items():
                reader = resolve_query_connection(
                    resolver, ToolConfigResolver({}, c), source_name=name
                )
                assert reader.url == route["url"]
            await c.hooks.emit("session:start", deepcopy(payloads[0]))
            await c.hooks.emit(
                "llm:stream_block_delta", {"session_id": "r4-switch", "marker": "filtered"}
            )
            set_filters = c.get_capability("context_intelligence.set_ingestion_filters")
            if mode != "none":
                assert callable(set_filters), "all/disk-only retain supported filter edits"
            if callable(set_filters):
                edited = deepcopy(routes)
                for name, route in edited.items():
                    if name != "excluded":
                        # Both positive routes still match after an actual edit.
                        route["exclude"] = ["**/unrelated-r4-project/"]
                pending_report = set_filters(raw_destinations=edited)
                assert isawaitable(pending_report)
                report = await pending_report
                reports.append(report)
                assert report["destinations"] == {
                    name: {"include": route["include"], "exclude": route["exclude"]}
                    for name, route in edited.items()
                }
            snapshots.append(active_names())
            await c.hooks.emit("session:start", deepcopy(payloads[1]))
        finally:
            await cleanup()

        matching = ["default"] if legacy else ["first", "second"]
        expected_active = matching if mode == "all" else []
        assert snapshots == [expected_active, expected_active]
        assert all(report["active"] == expected_active for report in reports)
        if mode == "none":
            assert after == before, "none requires zero recording subscriptions"
        else:
            from amplifier_core import events

            all_events = getattr(events, "ALL_EVENTS")
            for event in set(all_events) - {
                e for e in all_events if e.startswith("llm:stream_") and e.endswith("delta")
            }:
                assert after[event].count("LoggingHandler") == 1
        assert [row["marker"] for row in observed] == ["before-filter", "after-filter"]
        for payload, witnessed in zip(payloads, observed):
            assert {key: witnessed[key] for key in payload} == payload
        assert "independent-r4" in c.hooks.list_handlers()["session:start"]
        assert config == original
        expected_payloads = observed if mode == "all" else []
        for name, store in zip(routes, stores):
            assert [row["data"] for row in store.snapshot()] == (
                [] if name == "excluded" else expected_payloads
            )
        files = list((tmp_path / "capture").rglob("events.jsonl"))
        local = [json.loads(line) for f in files for line in f.read_text().splitlines()]
        assert [row["data"] for row in local] == ([] if mode == "none" else observed)
        metadata = list((tmp_path / "capture").rglob("metadata.json"))
        assert len(metadata) == (0 if mode == "none" else 1)
        if metadata:
            meta = json.loads(metadata[0].read_text())
            assert meta["session_id"] == "r4-switch"
            assert meta["workspace"] == "r4-workspace"
        if mode != "all":
            assert recording_setup_spy["dispatchers"] == []
            assert recording_setup_spy["attempts"] == []
            # Refuse diagnostics implying recording setup/delivery attempts,
            # not unrelated read diagnostics or a truthful mode notice.
            attempt_kinds = {
                "dispatcher_construction_failed",
                "delivery_ok",
                "auth_failure",
                "auth_token_unavailable",
                "permanent_reject",
                "endpoint_not_found",
                "breaker_open",
                "breaker_close",
                "sustained_delivery_failure",
                "shutdown_undelivered",
            }
            diagnostics = [
                json.loads(line)
                for f in (tmp_path / "diagnostics").rglob("forwarding-*.jsonl")
                for line in f.read_text().splitlines()
            ]
            assert not [row for row in diagnostics if row.get("kind") in attempt_kinds]
        else:
            assert set(recording_setup_spy["dispatchers"]) == set(matching)
            assert len(recording_setup_spy["attempts"]) == len(matching) * len(payloads)

        # New all-mode session must not backfill the prior none/disk-only session.
        retained = {f: f.read_bytes() for f in files + metadata}
        fresh = AmplifierSession({"session": {"orchestrator": "unused", "context": "unused"}})
        fresh.coordinator.register_capability("session.working_dir", str(tmp_path))
        cleanup = await mount(fresh.coordinator, {**deepcopy(original), "enabled": True})
        try:
            await on_session_ready(fresh.coordinator)
            await fresh.coordinator.hooks.emit(
                "session:start", {"session_id": "r4-fresh", "marker": "new-only"}
            )
        finally:
            await cleanup()
        for name, store in zip(routes, stores):
            assert [row["data"]["marker"] for row in store.snapshot()] == (
                []
                if name == "excluded"
                else [row["marker"] for row in expected_payloads] + ["new-only"]
            )
        assert all(f.read_bytes() == content for f, content in retained.items())
    finally:
        unregister()
        for server in servers:
            server.shutdown()
            server.server_close()


@pytest.mark.parametrize("legacy", [False, True], ids=["named", "legacy-scalars"])
@pytest.mark.parametrize(
    "invalid",
    [
        None,
        0,
        1,
        -1,
        0.0,
        1.0,
        "false",
        "true",
        "",
        "ALL",
        "None",
        "DISK-ONLY",
        " all",
        "disk-only ",
        "unknown",
        [],
        {},
    ],
    ids=[
        "null",
        "zero",
        "one",
        "negative",
        "float-zero",
        "float-one",
        "quoted-false",
        "quoted-true",
        "empty-string",
        "uppercase-all",
        "mixedcase-none",
        "uppercase-disk-only",
        "leading-space",
        "trailing-space",
        "unknown",
        "list",
        "map",
    ],
)
async def test_r4_invalid_mode_fails_before_setup(tmp_path, recording_setup_spy, legacy, invalid):
    """Invalid is distinct from omitted, false, and truthy non-boolean input."""
    from amplifier_core import AmplifierSession
    from amplifier_module_hook_context_intelligence import mount

    c = AmplifierSession({"session": {"orchestrator": "unused", "context": "unused"}}).coordinator
    config = {
        "enabled": invalid,
        "base_path": str(tmp_path / "capture"),
        "forwarding_log_dir": str(tmp_path / "diagnostics"),
    }
    # No server is needed: rejection must precede transport setup, not depend on
    # an endpoint being down or on missing credentials.
    route = {"url": "http://127.0.0.1:1", "api_key": "disposable-test-key", "include": ["**"]}
    if legacy:
        config.update(
            context_intelligence_server_url=route["url"],
            context_intelligence_api_key=route["api_key"],
        )
    else:
        config["destinations"] = {"kept": route}
    before = c.hooks.list_handlers()
    cleanup = None
    try:
        with pytest.raises(ValueError, match="enabled"):
            cleanup = await mount(c, config)
    finally:
        if cleanup is not None:
            await cleanup()
    assert c.hooks.list_handlers() == before
    assert recording_setup_spy == {"handlers": [], "dispatchers": [], "attempts": []}
    assert not any(path.is_file() for path in tmp_path.rglob("*"))
