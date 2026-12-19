"""SessionTranscriptTool — bounded native transcript retrieval for agents."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from amplifier_core.models import ToolResult
from context_intelligence.native_transcript import (
    CaptureLocator,
    ConfiguredCapture,
    NativeTranscriptError,
    TranscriptRequest,
    configure_capture_roots,
    is_capture_root_alias,
    read_configured_capture,
    read_native_transcript,
    render_native_transcript,
)
from context_intelligence.session_ids import (
    SessionResolutionError,
    is_safe_session_id,
    resolve_session_id,
)

_CAPTURE_RESOLVER_CAPABILITY = "context_intelligence.capture_resolver"
_HOOK_RESOLVER_CAPABILITY = "context_intelligence.hook_config_resolver"
_MAX_SESSIONS_PER_REQUEST = 3
_MAX_TOTAL_CONTENT_CHARS = 200_000
# A spawned sub-agent's capture directory is named `{parent_session_id}_{agent}`,
# so every session ID is a strict prefix of every capture it spawned. Prefix
# lookup must never let a derived capture stand in for the session that names it.
_DERIVED_CAPTURE_MARK = "_"


class SessionTranscriptTool:
    """Read bounded native transcripts without graph or provider-raw fallback."""

    def __init__(self, coordinator: Any, config: dict[str, Any] | None = None) -> None:
        if config is not None and not isinstance(config, dict):
            raise NativeTranscriptError(
                "invalid_capture_config", "tool mount config must be an object"
            )
        self._capture_roots = configure_capture_roots(
            config.get("capture_roots", {}) if config is not None else {}
        )
        self._coordinator = coordinator
        self._capture_resolver: Any | None = None
        self._hook_resolver: Any | None = None

    @property
    def name(self) -> str:
        return "session_transcript"

    @property
    def description(self) -> str:
        return (
            "Retrieve verbatim user and assistant messages from a native Context Intelligence "
            "capture or a trusted configured persisted transcript text projection, with role "
            "markers and available timestamps. Stored captures can contain "
            "sensitive content. USE WHEN the conversation itself is needed. DO NOT USE WHEN "
            "graph relationships, tool executions, or cross-session metrics are needed -- use "
            "graph_query."
        )

    @property
    def input_schema(self) -> dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "capture_root": {
                    "type": "string",
                    "pattern": "^[A-Za-z][A-Za-z0-9_-]{0,63}$",
                    "description": (
                        "Optional trusted configured capture alias, not a path. Reads one exact "
                        "capture; cannot be combined with session_ids or after_event_lines. "
                        "Keep this alias and after_event_line for every subsequent page."
                    ),
                },
                "session_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "maxItems": _MAX_SESSIONS_PER_REQUEST,
                    "description": (
                        "Optional full session IDs or unique prefixes (at least 8 characters). "
                        "Omit to retrieve the calling session. Use returned full IDs for pagination."
                    ),
                },
                "after_event_line": {
                    "type": "integer",
                    "minimum": 0,
                    "default": 0,
                    "description": "Physical line cursor in the selected events or transcript file.",
                },
                "after_event_lines": {
                    "type": "object",
                    "additionalProperties": {"type": "integer", "minimum": 0},
                    "description": (
                        "Per-session pagination cursors. Required instead of after_event_line "
                        "when requesting more than one session."
                    ),
                },
                "tail": {
                    "type": "boolean",
                    "default": False,
                    "description": (
                        "Read the most recent messages from the end of the transcript (up to "
                        "max_messages and max_content_chars). Cannot be combined with "
                        "after_event_line or after_event_lines."
                    ),
                },
                "max_messages": {"type": "integer", "minimum": 1, "maximum": 200, "default": 50},
                "max_content_chars": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_TOTAL_CONTENT_CHARS,
                    "default": 50_000,
                },
                "timestamp_every_seconds": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 86400,
                    "default": 300,
                },
                "format": {"type": "string", "enum": ["text", "json"], "default": "text"},
            },
            "additionalProperties": False,
        }

    @staticmethod
    def _coerce_locator(value: Any) -> CaptureLocator:
        if isinstance(value, CaptureLocator):
            return value
        if isinstance(value, dict):
            events_path = value.get("events_path")
            metadata_path = value.get("metadata_path")
            if isinstance(events_path, str) and isinstance(metadata_path, str):
                return CaptureLocator(Path(events_path), Path(metadata_path))
        raise NativeTranscriptError(
            "capture_unavailable",
            "capture resolver did not return events_path and metadata_path",
        )

    @staticmethod
    def _find_capture_metadata(base_path: Path, session_id: str) -> list[Path]:
        """Match directory names only; do not open every capture to resolve a prefix."""
        candidates: dict[str, list[Path]] = {}
        matched_names: set[str] = set()
        for project_dir in base_path.iterdir():
            sessions_dir = project_dir / "sessions"
            if not sessions_dir.is_dir():
                continue
            for session_dir in sessions_dir.iterdir():
                if not session_dir.name.startswith(session_id):
                    continue
                matched_names.add(session_dir.name)
                metadata_path = session_dir / "context-intelligence" / "metadata.json"
                if metadata_path.is_file():
                    candidates.setdefault(session_dir.name, []).append(metadata_path)

        # An exactly-named capture directory IS the requested session, even before
        # its metadata.json exists -- the logging handler writes that file lazily,
        # on the first event. Reporting the gap keeps a session whose capture is
        # still initialising from being answered with one of its own sub-agents.
        if session_id in matched_names and session_id not in candidates:
            raise NativeTranscriptError(
                "capture_unavailable",
                f"session {session_id!r} has a capture directory but no readable "
                "metadata.json; its capture is incomplete or still initialising",
            )
        derived = sorted(
            name for name in candidates if name.startswith(session_id + _DERIVED_CAPTURE_MARK)
        )
        if derived and len(derived) == len(candidates):
            raise NativeTranscriptError(
                "session_not_found",
                f"session {session_id!r} has no capture of its own; only sub-agent "
                f"sessions derived from it were captured. Candidates (up to 5): "
                f"{', '.join(derived[:5])}",
            )
        canonical_id = resolve_session_id(session_id, candidates)
        return candidates[canonical_id]

    def _resolve_locator(self, session_id: str) -> CaptureLocator:
        """Resolve through an embedding host first, then the mounted CI hook."""
        if self._capture_resolver is None:
            self._capture_resolver = self._coordinator.get_capability(_CAPTURE_RESOLVER_CAPABILITY)
        if self._capture_resolver is not None:
            resolve = getattr(self._capture_resolver, "resolve_capture", self._capture_resolver)
            if callable(resolve):
                return self._coerce_locator(resolve(session_id))

        if self._hook_resolver is None:
            self._hook_resolver = self._coordinator.get_capability(_HOOK_RESOLVER_CAPABILITY)
        session_dir = getattr(self._hook_resolver, "session_dir", None)
        if callable(session_dir):
            directory = session_dir(session_id)
            if isinstance(directory, (Path, str)):
                locator = CaptureLocator.from_session_dir(directory)
                base_path = getattr(self._hook_resolver, "base_path", None)
                if isinstance(base_path, (Path, str)):
                    try:
                        matches = self._find_capture_metadata(Path(base_path), session_id)
                    except SessionResolutionError as exc:
                        raise NativeTranscriptError(exc.code, str(exc)) from exc
                    except OSError as exc:
                        raise NativeTranscriptError(
                            "capture_unavailable", f"cannot search local captures: {exc}"
                        ) from exc
                    if len(matches) == 1:
                        return CaptureLocator(
                            events_path=matches[0].with_name("events.jsonl"),
                            metadata_path=matches[0],
                        )
                    if len(matches) > 1:
                        raise NativeTranscriptError(
                            "ambiguous_session",
                            f"session ID {session_id!r} is present in multiple capture roots",
                        )
                return locator
            raise NativeTranscriptError(
                "capture_unavailable",
                "hook capture resolver did not return a capture directory",
            )

        raise NativeTranscriptError(
            "capture_resolver_unavailable",
            "this host did not provide a Context Intelligence capture resolver; pass an explicit "
            "capture directory to the context-intelligence transcript CLI",
        )

    @staticmethod
    def _is_safe_session_id(value: object) -> bool:
        return is_safe_session_id(value)

    def _requested_sessions(self, input_data: dict[str, Any]) -> list[tuple[str, int]]:
        raw_ids = input_data.get("session_ids")
        if raw_ids is None:
            current_id = getattr(self._coordinator, "session_id", None)
            if not isinstance(current_id, str) or not self._is_safe_session_id(current_id):
                raise NativeTranscriptError(
                    "current_session_unavailable",
                    "this invocation has no safe runtime session identity; pass session_ids explicitly",
                )
            session_ids = [current_id]
        else:
            if (
                not isinstance(raw_ids, list)
                or not raw_ids
                or len(raw_ids) > _MAX_SESSIONS_PER_REQUEST
                or not all(self._is_safe_session_id(session_id) for session_id in raw_ids)
            ):
                raise NativeTranscriptError(
                    "invalid_request",
                    "session_ids must contain one to three opaque IDs without path separators or "
                    "glob metacharacters",
                )
            session_ids = raw_ids

        per_session = input_data.get("after_event_lines")
        if per_session is not None:
            if not isinstance(per_session, dict) or not all(
                self._is_safe_session_id(session_id)
                and isinstance(cursor, int)
                and not isinstance(cursor, bool)
                and cursor >= 0
                for session_id, cursor in per_session.items()
            ):
                raise NativeTranscriptError(
                    "invalid_request",
                    "after_event_lines must map safe session IDs to non-negative integer cursors",
                )
            if not set(per_session).issubset(session_ids):
                raise NativeTranscriptError(
                    "invalid_request", "after_event_lines includes an unrequested session ID"
                )
            return [(session_id, per_session.get(session_id, 0)) for session_id in session_ids]

        after_event_line = input_data.get("after_event_line", 0)
        if len(session_ids) > 1 and after_event_line:
            raise NativeTranscriptError(
                "invalid_request",
                "use after_event_lines for a paged request containing multiple sessions",
            )
        return [(session_id, after_event_line) for session_id in session_ids]

    def _requested_capture(self, input_data: dict[str, Any]) -> ConfiguredCapture:
        alias = input_data["capture_root"]
        if (
            not is_capture_root_alias(alias)
            or "session_ids" in input_data
            or "after_event_lines" in input_data
            or "capture_format" in input_data
        ):
            raise NativeTranscriptError(
                "invalid_request",
                "capture_root must be a safe alias without session_ids, after_event_lines or capture_format",
            )
        capture = self._capture_roots.get(alias)
        if capture is None:
            raise NativeTranscriptError(
                "configured_capture_unknown", "capture_root is not configured for this tool"
            )
        return capture

    async def execute(self, input_data: dict[str, Any]) -> ToolResult:
        if not isinstance(input_data, dict):
            return ToolResult(
                success=False,
                error={"type": "invalid_request", "message": "tool input must be an object"},
            )
        try:
            output_format = input_data.get("format", "text")
            if output_format not in ("text", "json"):
                raise NativeTranscriptError("invalid_request", "format must be text or json")
            capture = self._requested_capture(input_data) if "capture_root" in input_data else None
            sessions = (
                [(capture.session_id, input_data.get("after_event_line", 0))]
                if capture is not None
                else self._requested_sessions(input_data)
            )
            max_messages = input_data.get("max_messages", 50)
            max_content_chars = input_data.get("max_content_chars", 50_000)
            timestamp_every_seconds = input_data.get("timestamp_every_seconds", 300)
            tail = input_data.get("tail", False)
            if not isinstance(tail, bool):
                raise NativeTranscriptError("invalid_request", "tail must be a boolean")
            if tail and (
                "after_event_lines" in input_data or input_data.get("after_event_line", 0) != 0
            ):
                raise NativeTranscriptError(
                    "invalid_request",
                    "tail cannot be combined with after_event_line or after_event_lines",
                )
            if (
                not isinstance(max_content_chars, int)
                or isinstance(max_content_chars, bool)
                or not 1 <= max_content_chars <= _MAX_TOTAL_CONTENT_CHARS
            ):
                raise NativeTranscriptError(
                    "invalid_request",
                    "max_content_chars must be an integer between 1 and "
                    f"{_MAX_TOTAL_CONTENT_CHARS}",
                )
            per_session_chars = min(max_content_chars, _MAX_TOTAL_CONTENT_CHARS // len(sessions))
            pages = []
            for session_id, cursor in sessions:
                request = TranscriptRequest(
                    after_event_line=cursor,
                    max_messages=max_messages,
                    max_content_chars=per_session_chars,
                    timestamp_every_seconds=timestamp_every_seconds,
                    **({"tail": True} if tail else {}),
                )
                pages.append(
                    read_configured_capture(capture, request)
                    if capture is not None
                    else read_native_transcript(self._resolve_locator(session_id), request)
                )
        except NativeTranscriptError as exc:
            return ToolResult(success=False, error={"type": exc.code, "message": str(exc)})

        output: dict[str, Any] = {
            "status": "partial" if any(page.status == "partial" for page in pages) else "complete",
            "sessions": [page.as_dict() for page in pages],
            "limits": {
                "max_sessions": _MAX_SESSIONS_PER_REQUEST,
                "max_total_content_chars": _MAX_TOTAL_CONTENT_CHARS,
            },
        }
        if capture is not None:
            output["sessions"][0]["source"] = {
                "kind": "configured_capture",
                "capture_root": input_data["capture_root"],
                "capture_directory": str(capture.directory),
            }
            if capture.capture_format == "amplifier-transcript":
                output["sessions"][0]["source"].update(
                    source_format="amplifier-transcript",
                    source_file="transcript.jsonl",
                    cursor_unit="physical_line",
                )
        if output_format == "text":
            output["text"] = "\n\n".join(
                render_native_transcript(page, timestamp_every_seconds=timestamp_every_seconds)
                for page in pages
            )
        return ToolResult(success=True, output=output)
