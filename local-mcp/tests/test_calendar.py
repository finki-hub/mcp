from datetime import date

import httpx
import pytest

from app.schemas.calendar import CalendarCycle, EventStatus
from app.tools import calendar as calendar_tools
from app.tools.calendar import academic_calendar, class_days
from app.tools.session import PUBLISHED_NOTE, UNPUBLISHED_NOTE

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


def test_classes_list_the_holidays_among_them(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = [
        {"cycle": cycle, "name": name, "starts": starts, "ends": ends}
        for cycle, name, starts, ends in (
            ("first", "Настава", "2026-11-23", "2027-01-12"),
            ("first", "Неработни денови", "2027-01-06", "2027-01-07"),
            ("first", "Неработни денови", "2027-01-11", "2027-01-13"),
            ("first", "Неработен ден", "2027-01-19", "2027-01-19"),
            ("first", "Неработен ден", "2027-05-24", "2027-05-24"),
            ("first", "Неработен ден", "2026-10-12", "2026-10-12"),
            ("first", "Неработни денови", "2027-04-30", "2027-05-03"),
            ("second", "Неработен ден", "2027-01-08", "2027-01-08"),
        )
    ]
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)

    classes = academic_calendar(cycle=None, query="настава", today=_TODAY).events
    holidays = academic_calendar(
        cycle=None, query="неработен", academic_year="2026/2027", today=_TODAY
    ).events
    christmas = academic_calendar(cycle=None, query="Божиќ", today=_TODAY).events

    assert [e.days_without_classes for e in classes] == [
        ["2027-01-06", "2027-01-07", "2027-01-11", "2027-01-12"]
    ]
    assert [(e.starts, e.holiday) for e in christmas] == [
        ("2027-01-06", "Бадник, Божиќ"),
        ("2027-01-11", None),
    ]
    assert {e.starts: e.holiday for e in holidays if e.cycle == "first"} == {
        "2026-10-12": "Ден на народното востание, 11.10.",
        "2027-01-06": "Бадник, Божиќ",
        "2027-01-11": None,
        "2027-01-19": "Богојавление (Водици)",
        "2027-04-30": "Велики Петок, Ден на трудот, Велигден",
        "2027-05-24": "Св. Кирил и Методиј",
    }


def test_there_are_no_classes_in_the_midterm_week(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {"cycle": "first", "name": name, "starts": starts, "ends": ends}
        for name, starts, ends in (
            ("Настава", "2026-11-23", "2027-01-12"),
            ("Неработен ден", "2027-01-01", "2027-01-01"),
            ("Неработен ден", "2027-01-06", "2027-01-06"),
            ("Неработен ден", "2027-01-07", "2027-01-07"),
            ("Колоквиумска недела", "2027-01-09", "2027-01-16"),
            ("Неработен ден", "2027-01-19", "2027-01-19"),
        )
    ]
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)

    classes = academic_calendar(query="настава", today=_TODAY).events
    midterms = academic_calendar(query="колоквиумска", today=_TODAY).events
    christmas = academic_calendar(query="Божиќ", today=_TODAY).events

    assert [(e.ends, e.days_without_classes) for e in classes] == [
        ("2027-01-08", ["2027-01-01", "2027-01-06", "2027-01-07"])
    ]
    assert classes[0].status == EventStatus.ONGOING
    assert [(e.starts, e.classes) for e in midterms] == [
        (
            "2027-01-09",
            (
                "Во колоквиумската недела нема настава; последниот ден со настава "
                "пред неа е 2027-01-08"
            ),
        )
    ]
    assert [e.starts for e in christmas] == ["2027-01-01", "2027-01-06", "2027-01-07"]
    days = class_days(date(2026, 10, 10), date(2027, 1, 15), date(2027, 1, 5))
    assert days is not None
    assert (days.last, days.without) == ("2027-01-08", ["2027-01-06", "2027-01-07"])


def test_the_days_of_a_timetable_without_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {"name": name, "starts": starts, "ends": ends}
        for name, starts, ends in (
            ("Настава", "2026-10-01", "2026-11-13"),
            ("Колоквиумска недела", "2026-11-14", "2026-11-21"),
            ("Настава", "2026-11-23", "2027-01-12"),
            ("Неработен ден", "2027-01-07", "2027-01-07"),
        )
    ]
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)

    days = class_days(date(2026, 10, 10), date(2027, 1, 15), date(2026, 11, 18))

    assert days is not None
    assert days.last == "2027-01-12"
    assert days.without == ["2026-11-18", "2026-11-19", "2026-11-20", "2027-01-07"]
    over = class_days(date(2026, 10, 10), date(2027, 1, 15), date(2027, 1, 13))
    assert over is not None
    assert (over.last, over.without) == ("2027-01-12", [])
    assert class_days(date(2027, 2, 15), date(2027, 5, 28), date(2027, 1, 5)) is None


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


def test_coming_sessions_say_whether_their_schedule_is_published(
    calls: list[dict],
) -> None:
    before = academic_calendar(date_from=date(2026, 11, 1), today="2026-11-01")
    after = academic_calendar(date_from=date(2026, 11, 1), today="2026-11-30")

    assert [e.note for e in before.events if e.session] == [
        PUBLISHED_NOTE,
        UNPUBLISHED_NOTE,
    ]
    assert [e.note for e in after.events if e.session] == [None, UNPUBLISHED_NOTE]


def test_unread_schedules_are_not_taken_for_unpublished_ones(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail() -> dict[str, str]:
        msg = "down"
        raise httpx.ConnectError(msg)

    monkeypatch.setattr(calendar_tools, "schedule_links", fail)
    result = academic_calendar(query="сесија", today=_TODAY)

    assert [(e.session, e.schedule_url) for e in result.events] == [(None, None)]


_YEARS: list[dict[str, str]] = [
    {"cycle": "first", "name": name, "starts": starts, "ends": ends}
    for name, starts, ends in (
        ("Настава", "2026-02-16", "2026-05-25"),
        ("Неработни денови", "2026-04-10", "2026-04-13"),
        ("Неработен ден", "2026-05-01", "2026-05-01"),
        ("Јунска испитна сесија", "2026-06-05", "2026-07-04"),
        ("Септемвриска испитна сесија", "2026-08-24", "2026-09-25"),
        ("Упис на зимски семестар", "2026-09-14", "2026-09-25"),
        ("Настава", "2026-10-01", "2026-11-13"),
        ("Втора испитна сесија", "2027-06-02", "2027-07-02"),
        ("Трета испитна сесија", "2027-08-23", "2027-09-24"),
    )
]


@pytest.fixture
def _two_years(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: _YEARS)


@pytest.mark.usefixtures("_two_years")
@pytest.mark.parametrize(
    ("query", "year", "starts"),
    [
        ("септемвриска сесија", "2025/2026", "2026-08-24"),
        ("Септемвриската испитна сесија 2026/27", "2026/2027", "2027-08-23"),
        ("Јунска испитна сесија", "2026/2027", "2027-06-02"),
        ("junska sesija", "2025/2026", "2026-06-05"),
        ("упис", "2026/2027", "2026-09-14"),
        ("сесија во јуни", "2026/2027", "2027-06-02"),
        ("летниот семестар", "2025/2026", "2026-02-16"),
        ("настава зимски семестар", "2026/2027", "2026-10-01"),
    ],
)
def test_finds_an_event_of_an_academic_year(query: str, year: str, starts: str) -> None:
    result = academic_calendar(query=query, academic_year=year, today=_TODAY)
    assert [e.starts for e in result.events] == [starts]
    assert result.note is None


@pytest.mark.usefixtures("_two_years")
def test_a_session_is_found_by_its_month_when_the_calendar_numbers_it() -> None:
    result = academic_calendar(query="јунска сесија", today=_TODAY)
    assert [e.starts for e in result.events] == ["2027-06-02"]


@pytest.mark.usefixtures("_two_years")
def test_a_query_that_names_no_event_gives_the_whole_period() -> None:
    result = academic_calendar(
        date_from=date(2026, 2, 1),
        date_to=date(2026, 3, 31),
        query="почеток на летниот семестар",
        today=_TODAY,
    )
    assert [e.starts for e in result.events] == ["2026-02-16"]
    assert result.note is not None


@pytest.mark.usefixtures("_two_years")
def test_a_period_outside_the_calendar_says_what_it_covers() -> None:
    result = academic_calendar(
        date_from=date(2025, 8, 1), date_to=date(2025, 9, 30), today=_TODAY
    )
    assert result.events == []
    assert result.note is not None
    assert "2026-02-16" in result.note
    assert "2027-09-24" in result.note


@pytest.mark.usefixtures("_two_years")
@pytest.mark.parametrize(
    ("query", "count"),
    [("неработни денови", 2), ("неработен ден", 2), ("испитни сесии", 2)],
)
def test_singular_and_plural_find_the_same_events(query: str, count: int) -> None:
    result = academic_calendar(query=query, academic_year="2025/2026", today=_TODAY)
    assert len(result.events) == count
    assert result.note is None


def test_teaching_in_september_opens_the_next_academic_year(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row = {
        "cycle": "first",
        "name": "Настава",
        "starts": "2027-09-20",
        "ends": "2027-12-20",
    }
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: [row])
    assert academic_calendar(academic_year="2027/2028", today=_TODAY).events
    assert not academic_calendar(academic_year="2026/2027", today=_TODAY).events


def test_a_day_off_names_the_first_day_of_classes_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        {"cycle": cycle, "name": name, "starts": starts, "ends": ends}
        for cycle, name, starts, ends in (
            ("first", "Настава", "2026-11-23", "2027-01-12"),
            ("first", "Неработен ден", "2027-01-01", "2027-01-01"),
            ("first", "Неработен ден", "2027-01-06", "2027-01-06"),
            ("first", "Неработен ден", "2027-01-07", "2027-01-07"),
            ("first", "Неработен ден", "2027-01-12", "2027-01-12"),
            ("first", "Неработен ден", "2027-01-19", "2027-01-19"),
            ("second", "Неработен ден", "2027-01-08", "2027-01-08"),
        )
    ]
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)

    events = academic_calendar(cycle=None, today="2026-12-26").events

    assert {e.starts: e.next_class_day for e in events if e.cycle == "first"} == {
        "2026-11-23": None,
        "2027-01-01": "2027-01-04",
        "2027-01-06": "2027-01-08",
        "2027-01-07": "2027-01-08",
        "2027-01-12": None,
        "2027-01-19": None,
    }
    assert events[0].classes_resume == {
        "2027-01-01 (Нова година)": "2027-01-04",
        "2027-01-06 (Бадник)": "2027-01-08",
        "2027-01-07 (Божиќ)": "2027-01-08",
    }


def _calendar_of(*rows: tuple[str, str, str]) -> list[dict]:
    return [
        {"cycle": "first", "name": name, "starts": starts, "ends": ends}
        for name, starts, ends in rows
    ]


def test_movable_holidays_are_named(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _calendar_of(
        ("Настава", "2026-02-16", "2026-05-25"),
        ("Неработни денови", "2026-04-10", "2026-04-13"),
        ("Неработен ден", "2026-05-29", "2026-05-29"),
        ("Неработен ден", "2027-03-09", "2027-03-09"),
        ("Неработен ден", "2027-05-03", "2027-05-03"),
        ("Неработен ден", "2027-06-18", "2027-06-18"),
    )
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)

    def starts(query: str) -> list[str]:
        events = academic_calendar(query=query, today="2026-02-01").events
        return [event.starts for event in events]

    assert starts("Велигден") == ["2026-04-10", "2027-05-03"]
    assert starts("велигденски празници") == ["2026-04-10", "2027-05-03"]
    assert starts("Духовден") == ["2026-05-29", "2027-06-18"]
    holidays = {
        event.starts: event.holiday
        for event in academic_calendar(query="распуст", today="2026-02-01").events
    }
    assert holidays["2027-05-03"] == "Понеделник по Велигден, 2.5."
    assert holidays["2027-06-18"] == "Петок пред Духовден, 20.6."
    assert starts("Рамазан Бајрам") == ["2027-03-09"]
    assert starts("летен распуст") == [row["starts"] for row in rows[1:]]


def test_a_gap_in_the_calendar_says_what_follows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = _calendar_of(
        ("Колоквиумска недела", "2027-01-09", "2027-01-16"),
        ("Прва испитна сесија", "2027-01-18", "2027-02-12"),
    )
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)
    gap = academic_calendar(
        date_from=date(2027, 1, 17), date_to=date(2027, 1, 17), today=_TODAY
    )
    assert gap.events == []
    assert "Следен е „Прва испитна сесија“ од 2027-01-18" in (gap.note or "")
    other_year = academic_calendar(
        date_from=date(2027, 1, 10),
        date_to=date(2027, 1, 11),
        academic_year="2025/2026",
        today=_TODAY,
    )
    assert "Провери ја годината" in (other_year.note or "")


def test_there_are_no_classes_on_a_weekend(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = _calendar_of(
        ("Настава", "2026-11-23", "2027-01-08"),
        ("Неработен ден", "2027-01-06", "2027-01-06"),
    )
    monkeypatch.setattr(calendar_tools, "get_directus_items", lambda *_: rows)

    def classes(first: date, last: date | None) -> tuple[str | None, str | None]:
        event = academic_calendar(
            query="настава", date_from=first, date_to=last, today="2027-01-01"
        ).events[0]
        return event.classes, event.next_class_day

    saturday, sunday, monday = (date(2027, 1, day) for day in (2, 3, 4))
    assert classes(saturday, saturday) == (
        "На 2027-01-02 нема настава, викенд е",
        "2027-01-04",
    )
    assert classes(saturday, sunday) == (
        "На 2027-01-02 и 2027-01-03 нема настава, викенд е",
        "2027-01-04",
    )
    weekdays = (
        "Настава има само од понеделник до петок; во сабота и недела нема",
        None,
    )
    assert classes(monday, monday) == weekdays
    assert classes(saturday, monday) == weekdays
    assert classes(saturday, None) == weekdays
    whole_year = academic_calendar(
        query="настава", academic_year="2026/2027", date_to=sunday, today="2027-01-01"
    )
    assert whole_year.events[0].classes == weekdays[0]
