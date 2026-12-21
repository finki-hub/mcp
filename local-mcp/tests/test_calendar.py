from datetime import date

import httpx
import pytest

from app.schemas.calendar import CalendarCycle, EventStatus
from app.tools import calendar as calendar_tools
from app.tools.calendar import academic_calendar

_ROWS: list[dict[str, str]] = [
    {
        "cycle": "first",
        "name": "Колоквиумска недела",
        "starts": "2026-11-14",
        "ends": "2026-11-21",
    },
    {"cycle": "first", "name": "Настава", "starts": "2026-11-23", "ends": "2027-01-12"},
    {
        "cycle": "first",
        "name": "Неработен ден",
        "starts": "2026-12-08",
        "ends": "2026-12-08",
    },
    {
        "cycle": "first",
        "name": "Прва испитна сесија",
        "starts": "2027-01-18",
        "ends": "2027-02-12",
    },
    {
        "cycle": "second",
        "name": "Настава",
        "starts": "2026-10-01",
        "ends": "2027-01-15",
    },
]

_TODAY = "2026-12-21"


@pytest.fixture(autouse=True)
def _links(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        calendar_tools,
        "schedule_links",
        lambda: {"2026/2027 Зимски - Прв Колоквиум": "https://data.example/prv"},
    )


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    seen: list[dict] = []

    def fake(collection: str, params: dict) -> list[dict]:
        assert collection == "academic_calendar"
        seen.append(params)
        cycle = params.get("filter[cycle][_eq]")
        return [row for row in _ROWS if cycle in (None, row["cycle"])]

    monkeypatch.setattr(calendar_tools, "get_directus_items", fake)
    return seen


def test_lists_the_first_cycle_events_not_yet_over(calls: list[dict]) -> None:
    result = academic_calendar(today=_TODAY)
    assert calls[0]["filter[cycle][_eq]"] == "first"
    assert [(e.name, e.status) for e in result.events] == [
        ("Настава", EventStatus.ONGOING),
        ("Прва испитна сесија", EventStatus.UPCOMING),
    ]
    assert result.today == _TODAY
    assert result.note is None


def test_a_period_keeps_the_events_that_overlap_it(calls: list[dict]) -> None:
    result = academic_calendar(
        date_from=date(2026, 11, 20), date_to=date(2026, 12, 8), today=_TODAY
    )
    assert [(e.name, e.status) for e in result.events] == [
        ("Колоквиумска недела", EventStatus.PAST),
        ("Настава", EventStatus.ONGOING),
        ("Неработен ден", EventStatus.PAST),
    ]


def test_query_matches_part_of_the_name_ignoring_case_and_spacing(
    calls: list[dict],
) -> None:
    result = academic_calendar(query="  ИСПИТНА   сесија ", today=_TODAY)
    assert [e.name for e in result.events] == ["Прва испитна сесија"]


def test_both_cycles_when_no_cycle_is_given(calls: list[dict]) -> None:
    result = academic_calendar(cycle=None, today=_TODAY)
    assert "filter[cycle][_eq]" not in calls[0]
    assert {e.cycle for e in result.events} == {
        CalendarCycle.FIRST,
        CalendarCycle.SECOND,
    }


def test_explains_an_empty_answer(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: [])
    result = academic_calendar(cycle=CalendarCycle.SECOND, today=_TODAY)
    assert result.events == []
    assert result.note is not None


def test_sessions_carry_their_name_and_published_schedule(calls: list[dict]) -> None:
    result = academic_calendar(date_from=date(2026, 11, 1), today=_TODAY)

    assert [(e.name, e.session, e.schedule_url) for e in result.events] == [
        (
            "Колоквиумска недела",
            "2026/2027 Зимски - Прв Колоквиум",
            "https://data.example/prv",
        ),
        ("Настава", None, None),
        ("Неработен ден", None, None),
        ("Прва испитна сесија", "2026/2027 Јануари", None),
    ]


def test_the_dates_are_given_without_the_schedules(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> dict[str, str]:
        msg = "down"
        raise httpx.ConnectError(msg)

    monkeypatch.setattr(calendar_tools, "schedule_links", fail)
    result = academic_calendar(query="сесија", today=_TODAY)

    assert [(e.session, e.schedule_url) for e in result.events] == [
        ("2026/2027 Јануари", None)
    ]
