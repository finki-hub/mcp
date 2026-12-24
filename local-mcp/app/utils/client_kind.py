import logging
from collections.abc import Mapping
from contextvars import ContextVar
from typing import Any, Literal

from mcp.server.context import CallNext, HandlerResult, ServerRequestContext

logger = logging.getLogger(__name__)

type ClientKind = Literal[
    "chat-bot",
    "discord-bot",
    "claude",
    "chatgpt",
    "cursor",
    "vscode",
    "python-sdk",
    "other",
    "unknown",
]

# Substrings of a client's name or User-Agent. The first token found in either wins.
_TOKENS: tuple[tuple[str, ClientKind], ...] = (
    ("finki-hub-chat-bot", "chat-bot"),
    ("finki-hub-discord-bot", "discord-bot"),
    ("claude", "claude"),
    ("anthropic", "claude"),
    ("chatgpt", "chatgpt"),
    ("openai", "chatgpt"),
    ("cursor", "cursor"),
    ("visual studio code", "vscode"),
    ("vscode", "vscode"),
)
# The name the MCP Python SDK sends when its caller sets none.
_PYTHON_SDK_NAME = "mcp"

_client_kind: ContextVar[ClientKind] = ContextVar("client_kind", default="unknown")


def current_client_kind() -> ClientKind:
    """The kind of the client whose request is being handled."""
    return _client_kind.get()


def classify_client(name: str | None, user_agent: str | None) -> ClientKind:
    """Reduce what a client says about itself to a fixed kind.

    Both values are client-supplied text, so neither is ever sent to analytics.
    """
    candidates = [value.strip().lower() for value in (name, user_agent) if value]
    for token, kind in _TOKENS:
        if any(token in value for value in candidates):
            return kind
    if name is not None and name.strip().lower() == _PYTHON_SDK_NAME:
        return "python-sdk"
    return "other" if any(candidates) else "unknown"


def _classify_context(ctx: ServerRequestContext[Any, Any]) -> ClientKind:
    params = ctx.session.client_params
    headers: Mapping[str, str] | None = getattr(ctx.request, "headers", None)
    return classify_client(
        params.client_info.name if params is not None else None,
        headers.get("user-agent") if headers is not None else None,
    )


async def client_kind_middleware(
    ctx: ServerRequestContext[Any, Any],
    call_next: CallNext,
) -> HandlerResult:
    """Make the client's kind available to the analytics of this request."""
    try:
        kind = _classify_context(ctx)
    except Exception:
        logger.exception("Failed to classify the MCP client")
        kind = "unknown"
    token = _client_kind.set(kind)
    try:
        return await call_next(ctx)
    finally:
        _client_kind.reset(token)
