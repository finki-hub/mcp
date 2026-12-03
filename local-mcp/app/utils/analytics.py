import functools
import logging
import re
import time
from collections.abc import Awaitable, Callable
from enum import Enum

from posthog import Posthog

from app.utils.settings import Settings

logger = logging.getLogger(__name__)

_SERVICE = "local-mcp"
_DISTINCT_ID = "local-mcp-server"
_NETWORK_TIMEOUT_SECONDS = 3.0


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
    }
    if properties:
        event_properties.update(properties)

    try:
        _send("tool_called", event_properties)
    except Exception:
        logger.exception("Failed to capture PostHog event")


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
