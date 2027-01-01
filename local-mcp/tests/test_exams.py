from datetime import date
from functools import partial

import pytest

from app.schemas.course import AccreditationYear, StudyProgram
from app.schemas.exam import ExamRoom
from app.schemas.session import ComingExamSession
from app.tools import exam as exam_tools
from app.tools import room_aliases
from app.tools.directus_lookup import Found
from app.tools.exam import list_exams
from app.utils.http_client import EXAMS_CACHE_TTL

_COURSE_IDS = {"Дискретна математика": 57, "Калкулус 2": 58, "Педагогија": 59}
_JANUARY = "2025/2026 Јануари"
_COLLOQUIUM = "2026/2027 Зимски - Прв Колоквиум"


@pytest.fixture(autouse=True)
def _room_aliases(monkeypatch: pytest.MonkeyPatch) -> None:
    aliases = [{"name": "лаб. 200a", "room": {"name": "200аб", "location": "ТМФ"}}]
    monkeypatch.setattr(room_aliases, "get_directus_items", lambda *_args: aliases)


def _row(
    session: str,
    title: str,
    day: str | None,
    starts: str | None = None,
    courses: tuple[str, ...] = (),
) -> dict:
    return {
        "session": {"name": session},
        "title": title,
        "date": day,
        "starts": starts,
        "ends": None if starts is None else "10:00",
        "rooms": None if starts is None else "117, online",
        "room_links": []
        if starts is None
        else [{"room": {"name": "117", "location": "ТМФ", "floor": 1}}],
        "by_arrangement": day is None,
        "courses": [
            {"course": {"name": name, "id": _COURSE_IDS[name]}} for name in courses
        ],
    }


_ROWS = [
    _row(
        _JANUARY,
        "Дискретна математика",
        "2026-01-20",
        "08:00",
        ("Дискретна математика",),
    ),
    _row(_JANUARY, "Педагогија", "2026-01-22", "08:00", ("Педагогија",)),
    _row(_COLLOQUIUM, "Калкулус 2", "2026-11-16", "12:00", ("Калкулус 2",)),
    _row(
        _COLLOQUIUM,
        "Дискретна математика",
        "2026-11-14",
        "08:00",
        ("Дискретна математика",),
    ),
    _row(_COLLOQUIUM, "Педагогија", None, courses=("Педагогија",)),
    _row(_COLLOQUIUM, "Интернационални студенти", "2026-11-14", "13:00"),
]


def _change_row(session: str, kind: str, day: str, *course_ids: int) -> dict:
    before = {
        "date_before": "2026-11-13",
        "starts_before": "08:00",
        "ends_before": "10:00",
        "rooms_before": "117",
    }
    after = {"date": day, "starts": None, "ends": None, "rooms": None}
    return {
        "session": {"name": session},
        "kind": kind,
        "title": "Дискретна математика",
        # After midnight in Skopje.
        "changed_at": "2026-11-09T23:30:00.000Z",
        "courses": [{"course": {"id": course_id}} for course_id in course_ids],
        **(dict.fromkeys(before) if kind == "added" else before),
        **(dict.fromkeys(after) if kind == "removed" else after),
    }


@pytest.fixture(autouse=True)
def changes(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    rows: list[dict] = []
    monkeypatch.setattr(exam_tools, "_change_rows", lambda: rows)
    return rows


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    seen: list[dict] = []

    def fake_items(collection: str, params: dict, *, ttl: int) -> list[dict]:
        assert collection == "exams"
        assert ttl == EXAMS_CACHE_TTL
        seen.append(params)
        return _ROWS

    def fake_course(query: str) -> Found:
        if query == "ДМ":
            return Found({"id": 57, "name": "Дискретна математика"})
        if query == "Педагогија":
            return Found({"id": 59, "name": "Педагогија"})
        return Found(
            None, f"„{query}“ не е пронајден (предмети)", ["Дискретни структури 1"]
        )

    monkeypatch.setattr(exam_tools, "get_directus_items", fake_items)
    monkeypatch.setattr(exam_tools, "find_course", fake_course)
    monkeypatch.setattr(exam_tools, "coming_unpublished", lambda _today: [])
    monkeypatch.setattr(exam_tools, "former_course_names", dict)
    return seen


def test_without_filters_lists_the_newest_session_by_date_and_time(
    calls: list[dict],
) -> None:
    page = list_exams()
    assert [(e.title, e.date) for e in page.items] == [
        ("Дискретна математика", "2026-11-14"),
        ("Интернационални студенти", "2026-11-14"),
        ("Калкулус 2", "2026-11-16"),
        ("Педагогија", None),
    ]
    assert page.items[-1].by_arrangement is True
    assert page.items[1].courses is None
    assert [e.day for e in page.items] == ["сабота", "сабота", "понеделник", None]


def test_an_exam_with_a_day_but_no_time_says_so_and_comes_last_that_day(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict]
) -> None:
    unplaced = _row(_COLLOQUIUM, "Калкулус 2", "2026-11-14")
    monkeypatch.setattr(
        exam_tools, "get_directus_items", lambda *_args, **_kwargs: [unplaced, *_ROWS]
    )
    for page in (list_exams(), list_exams(date_from=date(2026, 11, 14))):
        assert [(e.title, e.starts, e.note is not None) for e in page.items[:3]] == [
            ("Дискретна математика", "08:00", False),
            ("Интернационални студенти", "13:00", False),
            ("Калкулус 2", None, True),
        ]
        assert all(e.note is None for e in page.items[3:])


def test_a_course_lists_its_exams_in_every_session_newest_first(
    calls: list[dict],
) -> None:
    page = list_exams(course=" ДМ ")
    assert page.course == "Дискретна математика"
    assert [(e.session, e.date) for e in page.items] == [
        (_COLLOQUIUM, "2026-11-14"),
        (_JANUARY, "2026-01-20"),
    ]


def test_a_course_held_by_arrangement_keeps_its_session_order(
    calls: list[dict],
) -> None:
    page = list_exams(course="Педагогија")
    assert [(e.session, e.by_arrangement) for e in page.items] == [
        (_COLLOQUIUM, True),
        (_JANUARY, False),
    ]
    assert page.items[0].courses == ["Педагогија"]


def test_an_unknown_course_answers_with_suggestions(calls: list[dict]) -> None:
    page = list_exams(course="xyz")
    assert page.total == 0
    assert page.error is not None
    assert page.suggestions == ["Дискретни структури 1"]
    assert calls == []


def test_a_session_matches_the_words_of_its_name_in_latin(calls: list[dict]) -> None:
    page = list_exams(session="januari 2026")
    assert {e.session for e in page.items} == {_JANUARY}
    page = list_exams(session="Јануари, 2026")
    assert {e.session for e in page.items} == {_JANUARY}


def test_upcoming_leaves_out_past_and_arranged_exams(calls: list[dict]) -> None:
    page = list_exams(upcoming=True, today=date(2026, 11, 15))
    assert [e.title for e in page.items] == ["Калкулус 2"]


def test_upcoming_lists_the_soonest_exams_first(calls: list[dict]) -> None:
    page = list_exams(upcoming=True, today=date(2026, 1, 1))
    assert [e.date for e in page.items] == [
        "2026-01-20",
        "2026-01-22",
        "2026-11-14",
        "2026-11-14",
        "2026-11-16",
    ]


def test_dates_list_the_exams_of_those_days_in_any_session(calls: list[dict]) -> None:
    page = list_exams(date_from=date(2026, 1, 22), date_to=date(2026, 11, 14))
    assert [(e.title, e.date) for e in page.items] == [
        ("Педагогија", "2026-01-22"),
        ("Дискретна математика", "2026-11-14"),
        ("Интернационални студенти", "2026-11-14"),
    ]
    page = list_exams(date_from=date(2026, 1, 23), date_to=date(2026, 1, 22))
    assert page.total == 0
    assert page.error is not None
    page = list_exams(course="Педагогија", date_to=date(2026, 12, 31))
    assert [e.date for e in page.items] == ["2026-01-22", None]


def test_a_session_without_exams_names_the_sessions_that_have_them(
    calls: list[dict],
) -> None:
    page = list_exams(course="ДМ", session="2026/2027 Јануари")
    assert page.total == 0
    assert page.error == (
        "Нема испити по „Дискретна математика“ во сесија „2026/2027 Јануари“"
    )
    assert page.suggestions == [_COLLOQUIUM, _JANUARY]
    page = list_exams(session="2026/2027 Јануари")
    assert page.error == "Нема испити во сесија „2026/2027 Јануари“"
    assert page.suggestions == [_COLLOQUIUM, _JANUARY]


def test_pages_the_list(calls: list[dict]) -> None:
    page = list_exams(limit=2)
    assert page.total == 4
    assert page.truncated is True
    assert len(page.items) == 2


def test_an_exam_names_the_rooms_its_schedule_names_stand_for(
    calls: list[dict],
) -> None:
    page = list_exams()
    assert page.items[0].rooms == "117, online"
    assert page.items[0].matched_rooms == [
        ExamRoom(name="117", location="ТМФ", floor="1")
    ]
    assert page.items[-1].matched_rooms is None
    assert "room_links.room.name" in calls[0]["fields"]


@pytest.mark.parametrize(
    ("course", "starts", "ends", "noted"),
    [
        ("ДМ", date(2026, 1, 1), date(2026, 1, 31), True),
        (None, date(2026, 1, 1), date(2026, 1, 31), False),
        ("ДМ", date(2026, 1, 12), date(2026, 1, 13), False),
        ("ДМ", date(2026, 1, 1), date(2026, 2, 28), False),
        ("ДМ", date(2026, 2, 1), date(2026, 2, 28), False),
        ("ДМ", date(2025, 1, 1), date(2025, 1, 31), False),
        ("ДМ", date(2026, 1, 1), None, False),
    ],
)
@pytest.mark.usefixtures("calls")
def test_a_month_mentions_its_sessions_exam_held_after_it(
    monkeypatch: pytest.MonkeyPatch,
    course: str | None,
    starts: date,
    ends: date | None,
    *,
    noted: bool,
) -> None:
    name = "Дискретна математика"
    rows = [
        _row("2025/2026 Зимски - Втор Колоквиум", name, "2026-01-12", "08:00", (name,)),
        _row(_JANUARY, name, "2026-02-03", "08:00", (name,)),
    ]
    monkeypatch.setattr(
        exam_tools, "get_directus_items", lambda *_args, **_kwargs: rows
    )
    page = list_exams(course=course, date_from=starts, date_to=ends)

    assert ("2026-02-03" in (page.note or "")) is noted
    if noted:
        assert [exam.date for exam in page.items] == ["2026-01-12", "2026-02-03"]


@pytest.mark.usefixtures("calls")
def test_the_session_note_keeps_to_the_other_filters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = "Дискретна математика"
    midterm = "2025/2026 Зимски - Втор Колоквиум"
    rows = [
        _row(midterm, name, "2026-01-12", "08:00", (name,)),
        _row(_JANUARY, name, "2026-02-03", "08:00", (name,)),
    ]
    monkeypatch.setattr(
        exam_tools, "get_directus_items", lambda *_args, **_kwargs: rows
    )
    january = partial(
        list_exams, course="ДМ", date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)
    )

    other = january(session="Колоквиум")
    past = january(upcoming=True, today=date(2026, 2, 4))
    coming = january(upcoming=True, today=date(2026, 1, 5))

    assert (other.note, past.note) == (None, None)
    assert ([e.date for e in other.items], past.items) == (["2026-01-12"], [])
    assert "2026-02-03" in (coming.note or "")


@pytest.mark.usefixtures("calls")
def test_an_exam_later_in_the_month_stays_out_of_the_asked_days(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    name = "Дискретна математика"
    rows = [_row(_JANUARY, name, "2026-01-25", "08:00", (name,))]
    monkeypatch.setattr(
        exam_tools, "get_directus_items", lambda *_args, **_kwargs: rows
    )
    page = list_exams(
        course="ДМ", date_from=date(2026, 1, 1), date_to=date(2026, 1, 21)
    )

    assert (page.items, page.note) == ([], None)


@pytest.mark.parametrize(
    ("today", "note"),
    [
        (
            date(2026, 11, 1),
            (
                "Денес е 2026-11-01. Сè уште не се одржани испитите на: 2026-11-14. "
                "Последниот одржан пред денес е на 2026-01-20."
            ),
        ),
        (
            date(2026, 1, 1),
            (
                "Денес е 2026-01-01. Сè уште не се одржани испитите на: 2026-01-20, "
                "2026-11-14."
            ),
        ),
        (
            date(2026, 11, 14),
            (
                "Денес е 2026-11-14. Има испит денес. "
                "Последниот одржан пред денес е на 2026-01-20."
            ),
        ),
        (date(2026, 12, 1), None),
    ],
)
def test_a_course_tells_its_coming_exams_from_the_held_ones(
    calls: list[dict], today: date, note: str | None
) -> None:
    assert list_exams(course="ДМ", today=today).note == note
    assert list_exams(course="ДМ", today=today, upcoming=True).note is None
    assert list_exams(today=today).note is None


def test_the_last_held_exam_is_looked_for_in_every_session(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict]
) -> None:
    rows = [
        _row(
            "2026/2027 Јуни",
            "Дискретна математика",
            "2027-06-05",
            courses=("Дискретна математика",),
        ),
        _row(
            "2025/2026 Јуни",
            "Дискретна математика",
            "2026-06-05",
            courses=("Дискретна математика",),
        ),
        *_ROWS,
    ]
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)
    note = list_exams(course="ДМ", session="Јуни", today=date(2026, 12, 1)).note or ""
    assert "2027-06-05" in note
    # The June row has no time, so it may have been moved.
    assert "Последниот одржан пред денес е на 2026-11-14" in note


def test_a_course_names_the_coming_sessions_it_has_exams_in(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict]
) -> None:
    def session(name: str) -> ComingExamSession:
        return ComingExamSession(session=name, starts="2027-01-18", ends="2027-02-12")

    monkeypatch.setattr(
        exam_tools,
        "coming_unpublished",
        lambda _today: [
            session("2026/2027 Јануари"),
            session("2026/2027 Јуни"),
            session(_COLLOQUIUM),
        ],
    )
    day = date(2026, 12, 1)
    for upcoming in (False, True):
        coming = list_exams(course="ДМ", today=day, upcoming=upcoming).coming or []
        assert [(row.session, row.starts, row.ends) for row in coming] == [
            ("2026/2027 Јануари", "2027-01-18", "2027-02-12")
        ]
        assert "уште не е објавен" in (coming[0].note or "")
    # Held by arrangement in November and on a day in January.
    arranged = list_exams(course="Педагогија", today=day).coming or []
    assert "2026/2027 Јануари" in [row.session for row in arranged]
    # Exams of years ago do not say when the course has them now.
    assert list_exams(course="ДМ", today=date(2029, 1, 1)).coming is None
    assert list_exams(today=day).coming is None


def test_a_course_missing_from_a_coming_schedule_says_so(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict]
) -> None:
    session = "2026/2027 Зимски - Втор Колоквиум"
    rows = [
        *_ROWS,
        _row(session, "Калкулус 2", "2027-01-11", "08:00", ("Калкулус 2",)),
        _row(session, "Калкулус 2", "2027-01-15", "08:00", ("Калкулус 2",)),
    ]
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)

    def coming(asked: str | None, today: date) -> list[tuple[str, str, str, str]]:
        page = list_exams(course="ДМ", session=asked, today=today)
        return [(r.session, r.starts, r.ends, r.note or "") for r in page.coming or []]

    day = date(2026, 12, 1)
    note = "Распоредот е објавен и предметот го нема во него"
    absent = [(session, "2027-01-11", "2027-01-15", note)]
    assert coming(None, day) == absent
    assert coming("втор колоквиум", day) == absent
    assert coming("втор колоквиум сесија", day) == absent
    assert coming("Јануари", day) == []
    assert coming(None, date(2027, 1, 16)) == []

    june = list_exams(
        course="ДМ", today=day, date_from=date(2026, 6, 1), date_to=date(2026, 6, 30)
    )
    assert june.coming is None

    rows.append(_row(session, "Дискретна (стара)", "2027-01-12", "08:00"))
    assert coming(None, day)[0][3] == (
        f"{note}; испити без препознаен предмет: Дискретна (стара)"
    )


def test_the_coming_sessions_keep_to_the_asked_one(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict]
) -> None:
    sessions = [
        ComingExamSession(session=name, starts="2027-01-18", ends="2027-02-12")
        for name in ("2026/2027 Јануари", "2027/2028 Зимски - Прв Колоквиум")
    ]
    monkeypatch.setattr(exam_tools, "coming_unpublished", lambda _today: sessions)
    page = list_exams(course="ДМ", session="januari", today=date(2026, 12, 1))
    assert [row.session for row in page.coming or []] == ["2026/2027 Јануари"]


@pytest.mark.parametrize(
    ("held", "midterms", "coming"),
    [
        ("2025/2026 Летен - Втор Колоквиум", "летниот", []),
        ("2025/2026 Зимски - Втор Колоквиум", "зимскиот", ["2026/2027"]),
        ("2025/2026 Јуни", None, ["2026/2027"]),
    ],
)
def test_a_course_is_missing_only_from_midterms_of_its_semester(
    monkeypatch: pytest.MonkeyPatch,
    calls: list[dict],
    held: str,
    midterms: str | None,
    coming: list[str],
) -> None:
    rows = [
        _row(held, "ДМ", "2026-06-03", "08:00", ("Дискретна математика",)),
        _row("2026/2027 Зимски - Втор Колоквиум", "Калкулус 2", "2027-01-11", "08:00"),
    ]
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)
    page = list_exams(course="ДМ", today=date(2026, 12, 1))
    assert [row.session[:9] for row in page.coming or []] == coming
    assert (midterms or "") in (page.midterms or "")
    assert (page.midterms is None) == (midterms is None)


def test_a_courses_coming_exams_include_those_by_arrangement(calls: list[dict]) -> None:
    # The midterm by arrangement is in the session of 14 to 16 November.
    def coming(
        course: str | None, date_from: date | None = None, date_to: date | None = None
    ) -> list[str]:
        page = list_exams(
            course=course,
            upcoming=True,
            today=date(2026, 11, 10),
            date_from=date_from,
            date_to=date_to,
        )
        return [e.session for e in page.items if e.by_arrangement]

    assert coming("Педагогија") == [_COLLOQUIUM]
    assert coming("Педагогија", date_from=date(2026, 11, 16)) == [_COLLOQUIUM]
    assert coming("Педагогија", date_from=date(2026, 11, 17)) == []
    assert coming("Педагогија", date_to=date(2026, 11, 13)) == []
    assert coming(None) == []

    after = list_exams(course="Педагогија", upcoming=True, today=date(2026, 11, 17))
    assert after.items == []
    january = list_exams(
        course="Педагогија", date_from=date(2026, 1, 1), date_to=date(2026, 1, 31)
    )
    assert [e.date for e in january.items] == ["2026-01-22"]


def test_a_slot_of_the_international_group_is_noted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = [
        _row(_COLLOQUIUM, "Структурно програмирање", "2026-11-14", "08:00"),
        _row(_COLLOQUIUM, "Structured programming (INT)", "2026-11-14", "16:00"),
        _row(_COLLOQUIUM, "Mathematics 2 INT", "2026-11-14", "17:00"),
        _row(_COLLOQUIUM, "Calculus 2", "2026-11-14", "18:00", ("Калкулус 2",)),
        _row(_COLLOQUIUM, "Калкулус 2 / Calculus 2", "2026-11-15"),
        _row(_COLLOQUIUM, "DevOps", "2026-11-16"),
    ]
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)

    regular, *international, bilingual, english_name = list_exams().items

    assert regular.note is None
    for other in (bilingual, english_name):
        assert "интернационалната" not in (other.note or "")
    assert len(international) == 3
    assert all("интернационалната група" in (e.note or "") for e in international)


def test_a_booking_of_a_room_is_not_an_exam(monkeypatch: pytest.MonkeyPatch) -> None:
    booking = _row(_COLLOQUIUM, "Обука", "2026-11-14", "12:00")
    rows = [booking | {"course_match": "ignored"}, *_ROWS]
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)

    page = list_exams()

    assert page.total == 4
    assert "Обука" not in {exam.title for exam in page.items}


def test_an_old_course_is_not_missing_when_a_similar_one_has_an_exam(
    monkeypatch: pytest.MonkeyPatch, calls: list[dict]
) -> None:
    today = date(2026, 11, 1)
    old = Found({"id": 90, "name": "Калкулус"})
    monkeypatch.setattr(exam_tools, "find_course", lambda _query: old)

    # A title that matched no course may still be the exam asked for.
    unsure = list_exams(course="калкулус", upcoming=True, today=today)
    assert calls
    assert "Интернационални студенти" in ((unsure.coming or [])[0].note or "")

    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: _ROWS[:-1])
    page = list_exams(course="калкулус", upcoming=True, today=today)
    assert [exam.course for exam in page.similar or []] == ["Калкулус 2"]
    assert page.coming is None

    other = Found({"id": 91, "name": "Стар предмет"})
    monkeypatch.setattr(exam_tools, "find_course", lambda _query: other)
    assert list_exams(course="стар", upcoming=True, today=today).coming is not None


def test_a_course_leaves_out_its_older_exams_and_says_so(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    course = ("Дискретна математика",)
    older = [
        _row("2020/2021 Јануари", course[0], "2021-01-26", "08:00", course),
        _row("2024/2025 Јуни", course[0], "2025-06-10", "08:00", course),
    ]
    monkeypatch.setattr(
        exam_tools, "get_directus_items", lambda *_a, **_k: [*_ROWS, *older]
    )
    ask = partial(list_exams, course="ДМ", today=date(2026, 12, 30))

    page = ask()
    assert [exam.session for exam in page.items] == [_COLLOQUIUM, _JANUARY]
    assert "Дадени се испитите од 2025/2026 наваму" in (page.note or "")
    assert "„2020/2021“" in (page.note or "")

    assert [exam.date for exam in ask(session="2020/2021").items] == ["2021-01-26"]
    assert [
        exam.date
        for exam in ask(date_from=date(2025, 6, 1), date_to=date(2025, 6, 30)).items
    ] == ["2025-06-10"]


def test_a_course_tells_what_changed_in_its_coming_sessions(
    calls: list[dict], changes: list[dict]
) -> None:
    changes += [
        _change_row(_COLLOQUIUM, "changed", "2026-11-14", 57),
        _change_row(_COLLOQUIUM, "changed", "2026-11-14", 58),
        _change_row(_JANUARY, "changed", "2026-01-20", 57),
    ]
    page = list_exams(course="ДМ", today=date(2026, 11, 10))
    assert len(page.items) == 2
    assert [change.model_dump() for change in page.changes or []] == [
        {
            "session": _COLLOQUIUM,
            "title": "Дискретна математика",
            "changed_on": "2026-11-10",
            "change": "сменети термин и простории",
            "before": "2026-11-13, 08:00-10:00, 117",
            "after": "2026-11-14, времето не е објавено",
        }
    ]
    assert list_exams(course="ДМ", session="Јануари").changes is None
    assert list_exams(today=date(2026, 11, 10)).changes is None


@pytest.mark.parametrize(
    ("after", "change"),
    [
        ({"rooms": "лаб. 2, 117"}, "сменет термин"),
        ({"date": "2026-11-13", "rooms": "117"}, "сменети простории"),
    ],
)
def test_a_change_names_what_is_different(
    calls: list[dict], changes: list[dict], after: dict, change: str
) -> None:
    row = _change_row(_COLLOQUIUM, "changed", "2026-11-14", 57)
    times = {"starts": "08:00", "ends": "10:00", "rooms_before": "117, лаб. 2"}
    changes.append(row | times | after)
    page = list_exams(course="ДМ", today=date(2026, 11, 10))
    assert [c.change for c in page.changes or []] == [change]


def test_an_exam_with_only_a_new_name_did_not_change(
    calls: list[dict], changes: list[dict]
) -> None:
    slot = {"date": "2026-11-13", "starts": "08:00", "ends": "10:00", "rooms": "117"}
    changes += [
        _change_row(_COLLOQUIUM, "removed", "", 57),
        _change_row(_COLLOQUIUM, "added", "", 57, 58) | slot,
    ]
    assert list_exams(course="ДМ", today=date(2026, 11, 10)).changes is None


def test_the_changes_of_one_exam_are_told_as_one(
    calls: list[dict], changes: list[dict]
) -> None:
    def slot(day: str, suffix: str = "") -> dict:
        times = {"date": day, "starts": "08:00", "ends": "10:00", "rooms": "117"}
        return {f"{key}{suffix}": value for key, value in times.items()}

    def at(kind: str, day: int, course: int, slots: dict) -> dict:
        row = _change_row(_COLLOQUIUM, kind, "", course)
        return row | {"changed_at": f"2026-11-0{day}T12:00:00.000Z"} | slots

    changes += [
        # Moved twice.
        at("changed", 2, 57, slot("2026-11-15") | slot("2026-11-14", "_before")),
        at("changed", 1, 57, slot("2026-11-14") | slot("2026-11-13", "_before")),
        # Added and removed again.
        at("removed", 2, 58, slot("2026-11-14", "_before")),
        at("added", 1, 58, slot("2026-11-14")),
        # Moved, then removed.
        at("removed", 2, 59, slot("2026-11-16", "_before")),
        at("changed", 1, 59, slot("2026-11-16") | slot("2026-11-12", "_before")),
    ]
    page = list_exams(changes=True, today=date(2026, 11, 10))
    assert [(c.change, c.before, c.after) for c in page.changes or []] == [
        (
            "сменет термин",
            "2026-11-13, 08:00-10:00, 117",
            "2026-11-15, 08:00-10:00, 117",
        ),
        ("отстранет термин", "2026-11-12, 08:00-10:00, 117", None),
    ]


def test_changes_lists_only_what_changed(
    calls: list[dict], changes: list[dict]
) -> None:
    today = date(2026, 11, 10)
    page = list_exams(changes=True, today=today)
    assert (page.total, page.changes) == (0, None)
    assert page.note == "Нема забележани промени во распоредот"

    changes += [
        _change_row(_COLLOQUIUM, "added", "2026-11-14", 57),
        _change_row(_COLLOQUIUM, "removed", "2026-11-14", 57),
        # No course: a booking of a room.
        _change_row(_COLLOQUIUM, "removed", "2026-11-14"),
        _change_row(_JANUARY, "removed", "2026-01-20", 57),
    ]
    page = list_exams(changes=True, today=today)
    assert (page.total, page.items) == (2, [])
    assert [(c.change, c.before, c.after) for c in page.changes or []] == [
        ("отстранет термин", "2026-11-13, 08:00-10:00, 117", None),
        ("додаден термин", None, "2026-11-14, времето не е објавено"),
    ]
    page = list_exams(changes=True, today=today, limit=1)
    assert (page.truncated, len(page.changes or [])) == (True, 1)
    page = list_exams(changes=True, session="Јануари", today=today)
    assert [c.session for c in page.changes or []] == [_JANUARY]


def test_a_course_with_only_older_exams_keeps_them(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    course = ("Дискретна математика",)
    row = _row("2020/2021 Јануари", course[0], "2021-01-26", "08:00", course)
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: [row])

    page = list_exams(course="ДМ", today=date(2026, 12, 30))
    assert [exam.date for exam in page.items] == ["2021-01-26"]
    assert "наваму" not in (page.note or "")


def test_a_program_and_year_list_its_exams_with_their_status(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[tuple] = []

    def statuses(*args: object) -> dict[str, str]:
        asked.append(args)
        return {
            "дискретна математика": "изборен",
            "педагогија": "задолжителен (сем. 1)",
        }

    monkeypatch.setattr(exam_tools, "program_course_statuses", statuses)
    page = list_exams(
        program=StudyProgram.KN,
        study_year=1,
        upcoming=True,
        today=date(2026, 11, 1),
    )
    assert asked == [(StudyProgram.KN, 1, AccreditationYear.Y2023)]
    assert page.program == "КН, акредитација 2023, 1. година"
    assert [(e.title, e.program_status, e.by_arrangement) for e in page.items] == [
        ("Педагогија", "задолжителен", True),
        ("Дискретна математика", "изборен", False),
    ]


def test_a_study_year_needs_its_program(calls: list[dict]) -> None:
    page = list_exams(study_year=1)
    assert page.items == []
    assert page.error is not None
    assert "`program`" in page.error


def test_a_program_mentions_what_its_list_may_miss(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    session = ComingExamSession(
        session="2026/2027 Јануари", starts="2027-01-18", ends="2027-02-12"
    )
    monkeypatch.setattr(exam_tools, "coming_unpublished", lambda _today: [session])
    monkeypatch.setattr(
        exam_tools,
        "program_course_statuses",
        lambda *_: {"дискретна математика": "задолжителен"},
    )
    asked = partial(list_exams, program=StudyProgram.KN, today=date(2026, 11, 1))

    page = asked(upcoming=True)
    assert page.note is not None
    assert "Интернационални студенти" in page.note
    assert page.coming is not None
    assert [item.session for item in page.coming] == ["2026/2027 Јануари"]
    assert asked(upcoming=True, date_to=date(2026, 11, 30)).coming is None


def test_a_program_lists_its_own_newest_session(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    rows = [row for row in _ROWS if row["session"]["name"] == _JANUARY]
    rows.append(_row(_COLLOQUIUM, "Калкулус 2", "2026-11-16", "12:00", ("Калкулус 2",)))
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)
    statuses = {"педагогија": "изборен"}
    monkeypatch.setattr(exam_tools, "program_course_statuses", lambda *_: statuses)

    page = list_exams(program=StudyProgram.IE, today=date(2026, 11, 1))
    assert [exam.session for exam in page.items] == [_JANUARY]

    statuses.clear()
    page = list_exams(program=StudyProgram.IE, today=date(2026, 11, 1))
    assert page.error == "Нема предмети за ИЕ, акредитација 2023"


def test_changes_keep_to_the_asked_program(
    calls: list[dict], changes: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    changes += [
        _change_row(_COLLOQUIUM, "added", "2026-11-14", 57)
        | {"courses": [{"course": {"id": 57, "name": "Дискретна математика"}}]},
        _change_row(_COLLOQUIUM, "added", "2026-11-14", 58)
        | {"courses": [{"course": {"id": 58, "name": "Калкулус 2"}}]},
    ]
    statuses = {"калкулус 2": "изборен"}
    monkeypatch.setattr(exam_tools, "program_course_statuses", lambda *_: statuses)
    page = list_exams(changes=True, program=StudyProgram.KN, today=date(2026, 11, 10))
    assert (page.total, page.program) == (1, "КН, акредитација 2023")


def test_an_exam_session_says_where_the_coming_midterms_are(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    midterms = "2026/2027 Зимски - Втор Колоквиум"
    title = "Калкулус 2"
    rows = [
        _row(midterms, title, "2027-01-09", "08:00", (title,)),
        _row(midterms, title, "2027-01-16", "08:00", (title,)),
        _row("2026/2027 Јануари", title, "2027-01-20", "08:00", (title,)),
    ]
    monkeypatch.setattr(exam_tools, "get_directus_items", lambda *_a, **_k: rows)
    statuses = {"калкулус 2": "изборен"}
    monkeypatch.setattr(exam_tools, "program_course_statuses", lambda *_: statuses)
    asked = partial(list_exams, program=StudyProgram.KN, upcoming=True)

    note = asked(session="Јануари", today=date(2027, 1, 1)).note
    assert note == (
        "Ова се испити, не колоквиуми. Претстојните колоквиуми се во сесија "
        f"„{midterms}“ (2027-01-09 до 2027-01-16)."
    )
    assert asked(session="Колоквиум", today=date(2027, 1, 1)).note is None
    assert asked(session="Јануари", today=date(2027, 1, 17)).note is None


def test_a_programs_mandatory_exams_come_first_in_each_session(
    calls: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    statuses = {"дискретна математика": "изборен", "педагогија": "задолжителен"}
    monkeypatch.setattr(exam_tools, "program_course_statuses", lambda *_: statuses)
    page = list_exams(program=StudyProgram.KN, date_from=date(2026, 1, 1))
    assert [(e.session, e.title) for e in page.items] == [
        (_JANUARY, "Педагогија"),
        (_JANUARY, "Дискретна математика"),
        (_COLLOQUIUM, "Педагогија"),
        (_COLLOQUIUM, "Дискретна математика"),
    ]


@pytest.mark.parametrize(
    ("asked", "words"),
    [
        ("Јануарска сесија", ["јануари"]),
        ("prva ispitna sesija", ["јануари"]),
        ("летен испитен рок", ["јуни"]),
        ("летна сесија 2026/2027", ["јуни", "2026", "2027"]),
        ("вторите колоквиуми", ["втор", "колоквиум"]),
        ("зимска колоквиумска недела", ["зимски", "колоквиум"]),
        (
            "2026/2027 Зимски - Втор Колоквиум",
            ["2026", "2027", "зимски", "втор", "колоквиум"],
        ),
    ],
)
def test_a_session_is_asked_for_in_other_words(asked: str, words: list[str]) -> None:
    assert exam_tools._session_words(asked) == words  # noqa: SLF001
