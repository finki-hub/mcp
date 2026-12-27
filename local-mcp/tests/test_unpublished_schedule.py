import pytest

from app.tools import calendar, session
from app.tools.session import (
    PUBLISHED_NOTE,
    UNPUBLISHED_NOTE,
    list_exam_session_schedules,
)


def test_an_unpublished_schedule_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    published = "2026/2027 Зимски - Втор Колоквиум"
    events = [
        {"name": "Колоквиумска недела", "starts": "2027-01-09", "ends": "2027-01-16"},
        {"name": "Прва испитна сесија", "starts": "2027-01-18", "ends": "2027-02-12"},
    ]
    monkeypatch.setattr(
        session, "get_exam_sessions", lambda: {published: "/exam-sessions/x"}
    )
    for module in (session, calendar):
        monkeypatch.setattr(
            module,
            "get_directus_items",
            lambda _name, _params: [{**event, "cycle": "first"} for event in events],
        )

    coming = list_exam_session_schedules(today="2026-12-26").coming
    assert [item.note for item in coming] == [None, UNPUBLISHED_NOTE]
    listed = calendar.academic_calendar(today="2026-12-26").events
    assert [event.note for event in listed] == [PUBLISHED_NOTE, UNPUBLISHED_NOTE]
