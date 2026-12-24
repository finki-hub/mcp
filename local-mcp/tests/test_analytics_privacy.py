import asyncio
from collections.abc import Awaitable
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
from mcp.client import Client
from mcp.server import MCPServer
from mcp.types import Implementation

from app.utils import analytics
from app.utils.client_kind import (
    classify_client,
    client_kind_middleware,
    current_client_kind,
)
from app.utils.settings import Settings


@pytest.fixture
def client(monkeypatch: pytest.MonkeyPatch) -> Mock:
    mock = Mock()
    monkeypatch.setattr(analytics._state, "client", mock)  # noqa: SLF001
    return mock


def test_init_is_noop_without_key(monkeypatch: pytest.MonkeyPatch) -> None:
    posthog_cls = Mock()
    monkeypatch.setattr(analytics, "Posthog", posthog_cls)
    settings = Mock(spec=Settings)
    settings.POSTHOG_KEY = ""
    settings.APP_REVISION = ""

    analytics.init_analytics(settings)

    posthog_cls.assert_not_called()
    assert analytics._state.client is None  # noqa: SLF001
    analytics.capture_tool_called("tool", 1.0, success=True)
    analytics.capture_exception(ValueError("x"))
    analytics.capture_lifecycle_event("server_started")


def test_init_sets_timeout_and_geoip(monkeypatch: pytest.MonkeyPatch) -> None:
    posthog_cls = Mock()
    monkeypatch.setattr(analytics, "Posthog", posthog_cls)
    monkeypatch.setattr(analytics._state, "client", None)  # noqa: SLF001
    settings = Mock(spec=Settings)
    settings.POSTHOG_KEY = "key"
    settings.APP_REVISION = ""
    settings.POSTHOG_HOST = "https://example.invalid"

    analytics.init_analytics(settings)

    kwargs = posthog_cls.call_args.kwargs
    assert kwargs["timeout"] == analytics._NETWORK_TIMEOUT_SECONDS  # noqa: SLF001
    assert kwargs["disable_geoip"] is True


def test_tool_error_has_no_message_or_traceback(client: Mock) -> None:
    try:
        raise ValueError("https://upstream.example/?q=secret")  # noqa: TRY301
    except ValueError as exc:
        analytics.capture_exception(exc, properties={"tool": "lookup"})

    tool_error = client.capture.call_args_list[0]
    (event,) = tool_error.args
    properties = tool_error.kwargs["properties"]
    assert event == "tool_error"
    assert properties["error_type"] == "ValueError"
    assert properties["tool"] == "lookup"
    assert "message" not in properties
    assert "traceback" not in properties
    assert "secret" not in str(properties)


def test_tool_error_keeps_upstream_status_code(client: Mock) -> None:
    exc = RuntimeError("https://upstream.example/?q=secret")
    exc.response = Mock(status_code=503)  # type: ignore[attr-defined]

    analytics.capture_exception(exc)

    properties = client.capture.call_args_list[0].kwargs["properties"]
    assert properties["status_code"] == 503
    assert "secret" not in str(properties)


@pytest.mark.parametrize("failing", ["tool_error", "$exception"])
def test_tool_error_and_exception_fail_independently(
    client: Mock,
    failing: str,
) -> None:
    sent: list[str] = []

    def capture(event: str, **_: object) -> None:
        if event == failing:
            raise RuntimeError("capture failed")
        sent.append(event)

    client.capture.side_effect = capture

    analytics.capture_exception(ValueError("x"))

    assert sent == [event for event in ("tool_error", "$exception") if event != failing]


def test_every_event_is_personless(client: Mock) -> None:
    analytics.capture_lifecycle_event("server_started")
    analytics.capture_lifecycle_event("server_stopped")
    analytics.capture_tool_called("tool", 1.0, success=True)
    analytics.capture_exception(RuntimeError("boom"))

    assert client.capture.call_count == 5
    for call in client.capture.call_args_list:
        assert call.kwargs["properties"]["$process_person_profile"] is False


def test_shutdown_calls_shutdown_only(client: Mock) -> None:
    analytics.shutdown_analytics()

    client.shutdown.assert_called_once_with()
    client.flush.assert_not_called()
    assert analytics._state.client is None  # noqa: SLF001


def _init_with_revision(
    monkeypatch: pytest.MonkeyPatch,
    revision: str,
) -> Mock:
    monkeypatch.setattr(analytics, "Posthog", Mock())
    monkeypatch.setattr(analytics._state, "app_revision", None)  # noqa: SLF001
    settings = Mock(spec=Settings)
    settings.POSTHOG_KEY = "key"
    settings.POSTHOG_HOST = "https://example.invalid"
    settings.APP_REVISION = revision
    analytics.init_analytics(settings)
    mock = Mock()
    monkeypatch.setattr(analytics._state, "client", mock)  # noqa: SLF001
    return mock


def test_events_carry_valid_app_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    mock = _init_with_revision(monkeypatch, "a" * 40)

    analytics.capture_lifecycle_event("server_started")
    analytics.capture_tool_called("tool", 1.0, success=True)
    analytics.capture_exception(ValueError("x"))

    assert mock.capture.call_count == 4
    for call in mock.capture.call_args_list:
        properties = call.kwargs["properties"]
        assert properties["app_revision"] == "a" * 40
        assert properties["service"] == "local-mcp"
        assert properties["$process_person_profile"] is False


@pytest.mark.parametrize("revision", ["", "abc123", "A" * 40, "a" * 39, "g" * 40])
def test_events_omit_invalid_app_revision(
    monkeypatch: pytest.MonkeyPatch,
    revision: str,
) -> None:
    mock = _init_with_revision(monkeypatch, revision)

    analytics.capture_lifecycle_event("server_started")

    properties = mock.capture.call_args.kwargs["properties"]
    assert "app_revision" not in properties
    assert properties["service"] == "local-mcp"
    assert properties["$process_person_profile"] is False


def test_exception_has_type_and_locations_only(client: Mock) -> None:
    @analytics.track_tool("lookup")
    async def failing(*, query: str) -> None:
        raise ValueError(f"https://upstream.example/?q={query}")

    with pytest.raises(ValueError, match="secret"):
        asyncio.run(_run(failing(query="secret")))

    events = {
        call.args[0]: call.kwargs["properties"]
        for call in client.capture.call_args_list
    }
    assert set(events) == {"$exception", "tool_error", "tool_called"}
    properties = events["$exception"]
    (exception,) = properties["$exception_list"]
    assert exception["type"] == "ValueError"
    assert exception["value"] == "Redacted"
    assert exception["mechanism"] == {"handled": True, "synthetic": False}
    frames = exception["stacktrace"]["frames"]
    assert frames[0]["filename"] == "app/utils/analytics.py"
    assert frames[0]["in_app"] is True
    assert frames[-1]["filename"] == "test_analytics_privacy.py"
    assert all(
        set(frame) == {"platform", "filename", "function", "lineno", "in_app"}
        for frame in frames
    )
    assert properties["$exception_fingerprint"] == "lookup:ValueError:unknown"
    assert properties["$process_person_profile"] is False
    assert "secret" not in str(client.capture.call_args_list)


async def _run[R](result: Awaitable[R]) -> R:
    return await result


@pytest.mark.parametrize(
    ("name", "user_agent", "kind"),
    [
        ("finki-hub-discord-bot", "node", "discord-bot"),
        ("mcp", "finki-hub-chat-bot", "chat-bot"),
        ("claude-ai", "finki-hub-chat-bot", "chat-bot"),
        ("claude-ai", None, "claude"),
        ("openai-mcp", None, "chatgpt"),
        ("cursor-vscode", None, "cursor"),
        ("Visual Studio Code", None, "vscode"),
        ("mcp", "python-httpx/0.28.1", "python-sdk"),
        ("someone's private client", "curl/8", "other"),
        (None, None, "unknown"),
        ("", "", "unknown"),
    ],
)
def test_client_kind_is_a_fixed_choice(
    name: str | None,
    user_agent: str | None,
    kind: str,
) -> None:
    assert classify_client(name, user_agent) == kind


def test_tool_events_carry_the_kind_of_the_calling_client(client: Mock) -> None:
    mcp = MCPServer("test", middleware=[client_kind_middleware])

    @mcp.tool()
    @analytics.track_tool("ping")
    async def ping() -> str:
        return "pong"

    async def call() -> None:
        info = Implementation(name="finki-hub-discord-bot", version="1")
        async with Client(mcp, client_info=info) as mcp_client:
            await mcp_client.call_tool("ping", {})

    asyncio.run(call())

    properties = client.capture.call_args.kwargs["properties"]
    assert properties["tool"] == "ping"
    assert properties["client_kind"] == "discord-bot"


def test_middleware_reads_the_user_agent_of_the_request() -> None:
    ctx = SimpleNamespace(
        session=SimpleNamespace(client_params=None),
        request=SimpleNamespace(headers={"user-agent": "finki-hub-chat-bot/1.0"}),
    )
    seen: list[str] = []

    async def call_next(_: object) -> None:
        seen.append(current_client_kind())

    asyncio.run(_run(client_kind_middleware(cast("Any", ctx), call_next)))

    assert seen == ["chat-bot"]
    assert current_client_kind() == "unknown"
