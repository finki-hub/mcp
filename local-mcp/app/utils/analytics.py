import functools
import logging
import re
import sysconfig
import time
import traceback
from collections.abc import Awaitable, Callable
from enum import Enum
from pathlib import Path

from posthog import Posthog

from app.utils.client_kind import current_client_kind
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

_SERVICE = "local-mcp"
_DISTINCT_ID = "local-mcp-server"
_NETWORK_TIMEOUT_SECONDS = 3.0

# The directory holding the ``app`` package; frame paths are reported relative to it.
_APP_ROOT = Path(__file__).resolve().parents[2]


class _AnalyticsState:
    client: Posthog | None = None
    app_revision: str | None = None


_state = _AnalyticsState()


def _send(event: str, properties: dict[str, object]) -> None:
    client = _state.client
    if client is None:
        return

    # Single shared distinct id: do not create a person profile per event.
    revision = {"app_revision": _state.app_revision} if _state.app_revision else {}
    client.capture(
        event,
        distinct_id=_DISTINCT_ID,
        properties={
            **properties,
            **revision,
            "$process_person_profile": False,
        },
    )


def init_analytics(settings: Settings) -> None:
    if re.fullmatch(r"[0-9a-f]{40}", settings.APP_REVISION):
        _state.app_revision = settings.APP_REVISION
    else:
        _state.app_revision = None
        if settings.APP_REVISION:
            logger.warning(
                "APP_REVISION is not a 40-character lowercase hex SHA; "
                "events will not carry app_revision",
            )
    if not settings.POSTHOG_KEY:
        logger.info("PostHog disabled (no POSTHOG_KEY); analytics is a no-op")
        _state.client = None
        return

    try:
        _state.client = Posthog(
            project_api_key=settings.POSTHOG_KEY,
            host=settings.POSTHOG_HOST,
            enable_exception_autocapture=False,
            timeout=_NETWORK_TIMEOUT_SECONDS,
            disable_geoip=True,
        )
    except Exception:
        logger.exception("Failed to initialise PostHog client; analytics is a no-op")
        _state.client = None


def shutdown_analytics() -> None:
    try:
        if _state.client is not None:
            _state.client.shutdown()
    except Exception:
        logger.exception("Failed to shut down PostHog client")
    finally:
        _state.client = None
        _state.app_revision = None


def capture_lifecycle_event(
    event: str,
    *,
    properties: dict[str, object] | None = None,
) -> None:
    if _state.client is None:
        return

    event_properties: dict[str, object] = {"service": _SERVICE}
    if properties:
        event_properties.update(properties)

    try:
        _send(event, event_properties)
    except Exception:
        logger.exception("Failed to capture PostHog lifecycle event")


def capture_tool_called(
    tool: str,
    duration_ms: float,
    *,
    success: bool,
    properties: dict[str, object] | None = None,
) -> None:
    if _state.client is None:
        return

    event_properties: dict[str, object] = {
        "service": _SERVICE,
        "tool": tool,
        "duration_ms": round(duration_ms, 2),
        "success": success,
        "client_kind": current_client_kind(),
    }
    if properties:
        event_properties.update(properties)

    try:
        _send("tool_called", event_properties)
    except Exception:
        logger.exception("Failed to capture PostHog event")


@functools.cache
def _library_roots() -> tuple[Path, ...]:
    roots = {
        Path(value).resolve()
        for key in ("purelib", "platlib", "stdlib", "platstdlib")
        if (value := sysconfig.get_paths().get(key))
    }
    return tuple(sorted(roots, key=lambda root: len(root.parts), reverse=True))


@functools.lru_cache(maxsize=1024)
def _frame_location(raw_path: str) -> tuple[str, bool]:
    """A frame's path relative to the app root or library root, and whether it is app code.

    Absolute paths are never sent: they can carry host or user names.
    """
    try:
        path = Path(raw_path).resolve()
    except OSError, ValueError:
        return Path(raw_path).name, False
    if path.is_relative_to(_APP_ROOT):
        relative = path.relative_to(_APP_ROOT).as_posix()
        if relative.startswith("app/"):
            return relative, True
    for root in _library_roots():
        if path.is_relative_to(root):
            return path.relative_to(root).as_posix(), False
    return path.name, False


def _exception_properties(exc: BaseException, tool: object) -> dict[str, object]:
    """Error Tracking fields: type and code locations, no message, source or locals."""
    kind = type(exc)
    exception_type = (
        kind.__qualname__
        if kind.__module__ == "builtins"
        else f"{kind.__module__}.{kind.__qualname__}"
    )
    frames: list[dict[str, object]] = []
    in_app_function = "unknown"
    for frame, lineno in traceback.walk_tb(exc.__traceback__):
        filename, in_app = _frame_location(frame.f_code.co_filename)
        function = frame.f_code.co_qualname
        # Every tool call starts in the tracking wrapper, which says nothing.
        if in_app and frame.f_code.co_filename != __file__:
            in_app_function = function
        frames.append(
            {
                "platform": "python",
                "filename": filename,
                "function": function,
                "lineno": lineno,
                "in_app": in_app,
            },
        )
    exception: dict[str, object] = {
        "type": exception_type,
        "value": "Redacted",
        "mechanism": {"handled": True, "synthetic": False},
    }
    if frames:
        exception["stacktrace"] = {"type": "raw", "frames": frames}
    return {
        "$exception_list": [exception],
        "$exception_fingerprint": (
            f"{tool or 'none'}:{exception_type}:{in_app_function}"
        ),
    }


def capture_exception(
    exc: BaseException,
    *,
    properties: dict[str, object] | None = None,
) -> None:
    if _state.client is None:
        return

    event_properties: dict[str, object] = {
        "service": _SERVICE,
        "error_type": type(exc).__name__,
        "client_kind": current_client_kind(),
    }
    # An upstream HTTP status tells failures of the same type apart without
    # sending the message, which may contain the request URL or query text.
    status_code = getattr(getattr(exc, "response", None), "status_code", None)
    if isinstance(status_code, int):
        event_properties["status_code"] = status_code
    if properties:
        event_properties.update(properties)

    try:
        _send("tool_error", event_properties)
    except Exception:
        logger.exception("Failed to capture PostHog tool error")

    try:
        _send(
            "$exception",
            {
                **event_properties,
                **_exception_properties(exc, event_properties.get("tool")),
            },
        )
    except Exception:
        logger.exception("Failed to capture PostHog exception")


def _arg_metadata(
    args: tuple[object, ...],
    kwargs: dict[str, object],
) -> dict[str, object]:
    # Tool arguments may contain user query text, so free text is emitted only
    # as its length. A choice from a fixed list (an Enum, such as `board` or
    # the `include` options) carries no user text and is emitted as its value.
    metadata: dict[str, object] = {"arg_count": len(args) + len(kwargs)}
    for name, value in kwargs.items():
        if isinstance(value, Enum):
            metadata[name] = value.value
        elif isinstance(value, str):
            metadata[f"{name}_length"] = len(value)
        elif (
            isinstance(value, list | tuple)
            and value
            and all(isinstance(item, Enum) for item in value)
        ):
            metadata[name] = sorted(str(item.value) for item in value)

    return metadata


def track_tool[**P, R](
    tool: str,
) -> Callable[[Callable[P, Awaitable[R]]], Callable[P, Awaitable[R]]]:
    def decorator(func: Callable[P, Awaitable[R]]) -> Callable[P, Awaitable[R]]:
        @functools.wraps(func)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            start = time.perf_counter()
            success = True
            try:
                return await func(*args, **kwargs)
            except Exception as exc:
                success = False
                capture_exception(exc, properties={"tool": tool})
                raise
            finally:
                duration_ms = (time.perf_counter() - start) * 1000
                capture_tool_called(
                    tool,
                    duration_ms,
                    success=success,
                    properties=_arg_metadata(args, kwargs),
                )

        return wrapper

    return decorator
