from datetime import UTC, datetime, timedelta

import httpx
import pytest

from app.tools import service_status as tool

_NOW = datetime(2026, 12, 24, 10, 0, tzinfo=UTC)


def _beats(statuses: list[int], *, last: datetime = _NOW) -> list[dict]:
    count = len(statuses)
    return [
        {
            "status": status,
            "time": f"{last - timedelta(minutes=count - 1 - index):%Y-%m-%d %H:%M:%S}.000",
        }
        for index, status in enumerate(statuses)
    ]


def _serve(
    monkeypatch: pytest.MonkeyPatch,
    services: dict[str, list[dict]],
) -> list[str]:
    names = list(services)
    calls: list[str] = []
    page = {
        "publicGroupList": [
            {
                "monitorList": [
                    {"id": index, "name": name, "url": f"https://{name}.example"}
                    for index, name in enumerate(names)
                ]
            }
        ]
    }
    heartbeats = {
        "heartbeatList": {str(i): services[name] for i, name in enumerate(names)},
    }

    def get(url: str) -> dict:
        calls.append(url)
        return heartbeats if "heartbeat" in url else page

    monkeypatch.setattr(tool, "_get", get)
    monkeypatch.setattr(tool, "_now", lambda: _NOW)
    monkeypatch.setattr(tool, "_cache", None)
    return calls


def test_services_are_split_by_their_last_check(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = _serve(
        monkeypatch,
        {
            "ok": _beats([1, 1, 1]),
            "back": _beats([1, 0, 0, 1, 1]),
            "fell": _beats([1, 1, 0, 0]),
            "long": _beats([0, 0, 0]),
            "after": _beats([3, 3, 0, 0]),
            "Ollama": _beats([0, 0]),
            "maintenance": _beats([1, 3]),
            "stale": _beats([1, 1], last=_NOW - timedelta(hours=1)),
            "new": [],
        },
    )

    result = tool.list_service_status()

    assert {s.name: s.note for s in result.down or []} == {
        "fell": "не работи од 24.12.2026 10:59",
        "long": "не работи подолго време, барем од 24.12.2026 10:58",
        "after": "не работи од 24.12.2026 10:59",
    }
    assert {s.name: s.note for s in result.up or []} == {
        "ok": None,
        "back": "повторно работи од 24.12.2026 10:59",
    }
    assert [s.name for s in result.unknown or []] == ["maintenance", "stale", "new"]
    assert result.checked_at == "24.12.2026 11:00"

    tool.list_service_status()
    assert len(calls) == 2


def test_an_unreadable_status_page_is_retried_after_a_minute(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _serve(monkeypatch, {"ok": _beats([1])})
    working = tool._get  # noqa: SLF001

    def fail(url: str) -> dict:
        raise httpx.ConnectError(url)

    monkeypatch.setattr(tool, "_get", fail)
    failed = tool.list_service_status()
    assert failed.error
    assert failed.up is None
    kept = tool._cache  # noqa: SLF001
    assert kept is not None

    monkeypatch.setattr(tool, "_get", working)
    assert tool.list_service_status().error
    monkeypatch.setattr(tool, "_cache", (kept[0] - 61, kept[1]))
    assert tool.list_service_status().error is None
