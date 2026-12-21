import httpx
import pytest

from app.tools import session as session_tools
from app.tools.session import list_exam_session_schedules

_TODAY = "2026-12-21"
_LINKS = {
    "2026/2027 Зимски - Прв Колоквиум": "/exam-sessions/2026-2027-zimski-prv",
    "2025/2026 Јануари": "/exam-sessions/2025-2026-januari",
}


def _event(name: str, starts: str, ends: str) -> dict[str, str]:
    return {"name": name, "starts": starts, "ends": ends}


_CALENDAR = [
    _event("Јануарска испитна сесија", "2026-01-20", "2026-02-13"),
    _event("Септемвриска испитна сесија", "2026-08-24", "2026-09-25"),
    _event("Колоквиумска недела", "2026-11-14", "2026-11-21"),
    _event("Настава", "2026-11-23", "2027-01-12"),
    _event("Колоквиумска недела", "2027-01-09", "2027-01-16"),
    _event("Прва испитна сесија", "2027-01-18", "2027-02-12"),
    _event("Колоквиумска недела", "2027-04-03", "2027-04-10"),
    _event("Колоквиумска недела", "2027-05-25", "2027-06-01"),
    _event("Втора испитна сесија", "2027-06-02", "2027-07-02"),
    _event("Трета испитна сесија", "2027-08-23", "2027-09-24"),
]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(session_tools, "get_exam_sessions", lambda: _LINKS)
    monkeypatch.setattr(
        session_tools, "get_directus_items", lambda _collection, _params: _CALENDAR
    )


def test_coming_sessions_are_named_as_their_schedules() -> None:
    page = list_exam_session_schedules(today=_TODAY)

    assert [item.session for item in page.coming] == [
        "2026/2027 Зимски - Втор Колоквиум",
        "2026/2027 Јануари",
        "2026/2027 Летен - Прв Колоквиум",
        "2026/2027 Летен - Втор Колоквиум",
        "2026/2027 Јуни",
        "2026/2027 Септември",
    ]


def test_a_past_year_still_shows_the_session_about_to_start() -> None:
    page = list_exam_session_schedules(
        academic_year="2025/2026", query="januari", today=_TODAY
    )

    assert [item.session for item in page.items] == ["2025/2026 Јануари"]
    [coming] = page.coming
    assert (coming.session, coming.starts, coming.ends) == (
        "2026/2027 Јануари",
        "2027-01-18",
        "2027-02-12",
    )
    assert "download_url" not in coming.model_dump()


def test_an_ongoing_session_links_its_published_schedule() -> None:
    page = list_exam_session_schedules(query="Прв Колоквиум", today="2026-11-21")

    assert page.coming[0].download_url is not None
    assert page.coming[0].download_url.endswith("/exam-sessions/2026-2027-zimski-prv")


def test_schedules_are_listed_without_the_calendar(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(_collection: str, _params: dict) -> list[dict]:
        msg = "down"
        raise httpx.ConnectError(msg)

    monkeypatch.setattr(session_tools, "get_directus_items", fail)
    page = list_exam_session_schedules(today=_TODAY)

    assert page.total == len(_LINKS)
    assert page.coming == []


@pytest.mark.parametrize(
    "query", ["Јануари 2026", "2025/2026 Јануари", "јануарска сесија", "januarska"]
)
def test_a_year_or_an_inflected_month_still_finds_the_coming_session(
    query: str,
) -> None:
    page = list_exam_session_schedules(query=query, today=_TODAY)

    assert [item.session for item in page.coming] == ["2026/2027 Јануари"]


def test_a_session_moved_to_the_next_month_keeps_its_name(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    moved = [
        _event("Втора испитна сесија", "2027-05-31", "2027-07-02"),
        _event("Трета испитна сесија", "2027-09-01", "2027-09-30"),
    ]
    monkeypatch.setattr(
        session_tools, "get_directus_items", lambda _collection, _params: moved
    )
    page = list_exam_session_schedules(today=_TODAY)

    assert [item.session for item in page.coming] == [
        "2026/2027 Јуни",
        "2026/2027 Септември",
    ]
