import json

import anyio
import pytest
from mcp.types import CallToolResult

from app.main import app
from app.schemas.course_details import CourseInclude
from app.schemas.staff_details import StaffInclude
from app.schemas.timetable import TimetableDay
from app.tools import (
    calendar,
    course_details,
    directus_lookup,
    faculty,
    room,
    schedule,
    staff_details,
    teaching_history,
)
from app.tools.directus_lookup import Found
from app.tools.schedule import _unknown_group
from app.tools.schedule import schedule as schedule_of
from app.tools.staff_details import get_staff

_STAFF = [
    {"id": 4, "name": "Александра Каневче Дединец"},
    {"id": 23, "name": "Весна Димитриевска Ристовска"},
    {"id": 24, "name": "Весна Димитрова"},
    {"id": 50, "name": "Марко Марковски"},
    {"id": 51, "name": "Марко Марковски"},
]
_PROFILE = {
    "id": 24,
    "name": "Весна Димитрова",
    "title": "д-р",
    "position": "Редовен професор",
    "active": True,
    "email": "vesna.dimitrova@finki.ukim.mk",
    "cabinet": "209",
    "consultations": None,
    "courses": None,
    "profile": None,
    "doctoral_mentor": True,
}
_COURSES = [
    {
        "id": 9,
        "name": "Алгоритми и податочни структури",
        "name_en": "Algorithms and Data Structures",
        "abbreviation": "АПС",
    },
    {
        "id": 20,
        "name": "Криптографија",
        "name_en": "Cryptography",
        "abbreviation": None,
    },
]
_ROOMS = [
    {"id": 1, "name": "Б2.2", "location": "Бараки"},
    {"id": 2, "name": "117", "location": "ТМФ"},
    {"id": 3, "name": "117", "location": "Бараки"},
]
_TIMETABLES = [{"id": 1, "title": "raspored-zimski-2026-27-W"}]


def _slot(**values: object) -> dict:
    return {
        "subject": "Алгоритми и податочни структури",
        "kind": "п",
        "day": 1,
        "starts": "08:10",
        "ends": "09:45",
        "groups": "2г-КН, 2г-КИ",
        "classroom": "Б 2.2",
        "teachers": "Весна Димитрова",
        "course": {"id": 9, "name": "Алгоритми и податочни структури"},
        "room": {"id": 1, "name": "Б2.2", "location": "Бараки"},
        "staff": [{"staff": {"id": 24, "name": "Весна Димитрова"}}],
        **values,
    }


_SLOTS = [
    _slot(day=3, starts="12:00"),
    _slot(),
    _slot(
        subject="Криптографија",
        kind="ав",
        day=2,
        groups="3г-СИИС",
        teachers="Александра Дединец",
        course={"id": 20, "name": "Криптографија"},
        room={"id": 2, "name": "117", "location": "ТМФ"},
        staff=[{"staff": {"id": 4, "name": "Александра Каневче Дединец"}}],
    ),
    _slot(
        subject="Онлајн предавање",
        course=None,
        room=None,
        classroom="online",
        teachers="Демонстратор 4",
        staff=[],
        groups="1г-КН",
        day=5,
    ),
    _slot(
        subject="Структурно програмирање",
        course=None,
        groups="1г-ИМБ",
        day=4,
        teachers="Весна Димитрова, Демонстратор 1",
        staff=[
            {
                "staff": {"id": 24, "name": "Весна Димитрова"},
                "teacher": "Весна Димитрова",
            },
        ],
    ),
    _slot(subject="Без ден", day=None, groups="1г-ИМБ"),
]


_OFFICES = [{"name": "209", "type": "Кабинет", "location": "ТМФ", "floor": 1}]


def _items(collection: str, params: dict[str, str | int]) -> list[dict]:
    if collection == "staff":
        return [_PROFILE] if "filter[id][_eq]" in params else _STAFF
    if collection == "course_teaching":
        return [
            {"role": "professor", "periods": 3, "course": {"name": "Криптографија"}}
        ]
    if collection == "bachelor_thesis_staff":
        return [
            {
                "role": "mentor",
                "year": 2025,
                "thesis": {
                    "title": "Стара",
                    "submitted": "2025-01-01",
                    "status": "Одбрана",
                },
            },
            {
                "role": "mentor",
                "year": 2026,
                "thesis": {
                    "title": "Нова",
                    "submitted": "2026-11-01",
                    "status": "Пријава",
                },
            },
            {
                "role": "member",
                "year": 2026,
                "thesis": {"title": "Туѓа", "status": "Одбрана"},
            },
        ]
    if collection == "master_thesis_staff":
        finished = {"title": "М", "status": "24. Магистерската е завршена."}
        in_progress = {"title": "Н", "status": "20. Одлука од ННС"}
        return [
            {"role": "president", "year": 2026, "thesis": finished},
            {"role": "president", "thesis": in_progress},
        ]
    if collection == "doctoral_dissertations":
        assert params["filter[mentor][_eq]"] == 24
        return [
            {
                "title": "Докторска",
                "student_name": "Д. Докторанд",
                "year": 2024,
                "presented": "2024-05-10",
            },
        ]
    if collection == "staff_openalex_profiles":
        return [{"openalex_id": "A5000000001"}]
    if collection == "degree_programs":
        return [{"code": "BKK23_2", "name": "Безбедност, криптографија и кодирање"}]
    if collection == "course_accreditation_staff":
        return [{"course": {"name": "Криптографија"}, "generation": {"code": "2023"}}]
    if collection in {"institutes", "faculty_centers", "faculty_body_members"}:
        return []
    return {
        "courses": _COURSES,
        "rooms": _ROOMS,
        "timetables": _TIMETABLES,
        "timetable_slots": _SLOTS,
    }[collection]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (directus_lookup, faculty, schedule, staff_details):
        monkeypatch.setattr(module, "get_directus_items", _items)
    monkeypatch.setattr(teaching_history, "get_directus_items", lambda *_: [])
    monkeypatch.setattr(room, "get_rooms", lambda: _OFFICES)


def test_staff_schedule_is_sorted_by_day_and_time() -> None:
    result = schedule_of(staff="vesna dimitrova")

    assert result.matched == {"staff": "Весна Димитрова"}
    assert result.timetable == "raspored-zimski-2026-27-W"
    assert [(e.day, e.starts) for e in result.entries or []] == [
        (TimetableDay.MONDAY, "08:10"),
        (TimetableDay.WEDNESDAY, "12:00"),
        (TimetableDay.THURSDAY, "08:10"),
    ]
    assert (result.entries or [])[0].room == "Б2.2 (Бараки)"


def test_course_by_abbreviation_and_day() -> None:
    result = schedule_of(course="АПС", day=TimetableDay.WEDNESDAY)

    assert result.matched == {"course": "Алгоритми и податочни структури"}
    assert [e.starts for e in result.entries or []] == ["12:00"]


def test_a_course_of_the_other_semester_says_when_it_is_held(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def items(collection: str, params: dict) -> list[dict]:
        if collection == "timetable_slots":
            return [slot for slot in _SLOTS if slot["course"] is None]
        if collection == "course_curricula":
            assert params["filter[course][_eq]"] == 20
            return [{"entry": {"semester": 4}}, {"entry": {"semester": 6}}]
        return _items(collection, params)

    monkeypatch.setattr(schedule, "get_directus_items", items)
    monkeypatch.setattr(calendar, "get_directus_items", lambda *_: [])
    notes = []
    for days in ("(10/10/2026 - 15/1/2027)", "(15/2/2027 - 28/5/2027)"):
        timetable = {"id": 1, "title": f"raspored {days}"}
        monkeypatch.setattr(schedule, "current_timetable", lambda t=timetable: t)
        result = schedule_of(course="Криптографија")
        assert result.entries == []
        notes.append(result.note)

    assert notes == ["„Криптографија“ се слуша во летен семестар.", None]


def test_the_rest_of_a_timetable_names_the_days_without_classes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timetable = {"id": 1, "title": "raspored-W (10/10/2026 - 15/1/2027)"}
    rows = [
        {"name": "Настава", "starts": "2026-11-23", "ends": "2027-01-12"},
        {"name": "Неработен ден", "starts": "2027-01-07", "ends": "2027-01-07"},
    ]
    monkeypatch.setattr(schedule, "current_timetable", lambda: timetable)
    monkeypatch.setattr(calendar, "get_directus_items", lambda *_: rows)

    result = schedule_of(group="2г-КН", today="2026-12-26")

    assert result.entries
    assert result.classes_until == "2027-01-12"
    assert result.days_without_classes == ["2027-01-07"]
    assert result.last_dates == {
        "Понеделник": "2027-01-11",
        "Вторник": "2027-01-12",
        "Среда": "2027-01-06",
        "Четврток": "2026-12-31",
        "Петок": "2027-01-08",
    }


def test_a_course_schedule_ends_with_the_classes_not_the_timetable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    timetable = {"id": 1, "title": "raspored-W (10/10/2026 - 15/1/2027)"}
    rows = [{"name": "Настава", "starts": "2026-11-23", "ends": "2027-01-12"}]
    course = {"id": 20, "name": "Криптографија"}
    monkeypatch.setattr(course_details, "find_course", lambda _: Found(record=course))
    monkeypatch.setattr(course_details, "get_directus_items", lambda *_: [course])
    monkeypatch.setattr(course_details, "current_timetable", lambda: timetable)
    slots = [{"course": course, "subject": "Криптографија", "day": 2}]
    monkeypatch.setattr(course_details, "timetable_slots", lambda _: slots)
    monkeypatch.setattr(schedule, "skopje_today", lambda: "2026-12-26")
    monkeypatch.setattr(calendar, "get_directus_items", lambda *_: rows)

    details = course_details.get_course("крипто", [CourseInclude.SCHEDULE])

    assert details.classes_until == "2027-01-12"
    assert details.last_dates is not None
    assert max(details.last_dates.values()) == "2027-01-12"

    # A course of the other semester has no classes left to end.
    slots.clear()
    details = course_details.get_course("крипто", [CourseInclude.SCHEDULE])
    assert details.classes_until is None
    assert details.last_dates is None


def test_filters_combine_with_and() -> None:
    assert schedule_of(staff="Весна Димитрова", course="Криптографија").entries == []


def test_a_room_name_in_two_buildings_asks_for_the_location() -> None:
    result = schedule_of(room="117")

    assert result.entries is None
    assert result.suggestions == ["117 (ТМФ)", "117 (Бараки)"]
    assert [e.course for e in schedule_of(room="117 (ТМФ)").entries or []] == [
        "Криптографија",
    ]


def test_group_matches_the_start_of_a_class_name() -> None:
    result = schedule_of(group="3г-сиис")

    assert [e.course for e in result.entries or []] == ["Криптографија"]


def test_unlinked_slot_keeps_the_timetable_names() -> None:
    (entry,) = schedule_of(group="1г-КН").entries or []

    assert entry.course == "Онлајн предавање"
    assert entry.room == "online"
    assert entry.staff == ["Демонстратор 4"]


def test_a_joint_class_is_found_by_either_course() -> None:
    _SLOTS.append(
        _slot(
            subject="Избрани теми од математика / Криптографија",
            course=None,
            courses=[
                {"course": {"id": 20, "name": "Криптографија"}},
                {"course": {"id": 21, "name": "Избрани теми од математика"}},
            ],
            groups="1г-ПИТ",
            day=4,
            starts="12:00",
        ),
    )
    try:
        result = schedule_of(course="Криптографија", day=TimetableDay.THURSDAY)
    finally:
        _SLOTS.pop()

    assert [e.course for e in result.entries or []] == [
        "Избрани теми од математика / Криптографија",
    ]


def test_linked_and_unlinked_teachers_are_both_listed() -> None:
    (entry,) = schedule_of(group="1г-ИМБ").entries or []

    assert entry.staff == ["Весна Димитрова", "Демонстратор 1"]


def test_a_slot_without_a_weekday_is_left_out() -> None:
    assert [e.course for e in schedule_of(group="1г-ИМБ").entries or []] == [
        "Структурно програмирање",
    ]


def test_two_staff_members_with_one_name_are_not_chosen_between() -> None:
    result = schedule_of(staff="Марко Марковски")

    assert result.entries is None
    assert result.suggestions == ["Марко Марковски"]


def test_ambiguous_staff_returns_suggestions() -> None:
    result = schedule_of(staff="Весна")

    assert result.entries is None
    assert result.suggestions == ["Весна Димитриевска Ристовска", "Весна Димитрова"]


def test_a_filter_is_required() -> None:
    assert schedule_of(group="  ").error


def test_get_staff_includes_only_what_is_asked() -> None:
    brief = get_staff("Весна Димитрова")

    assert brief.staff is not None
    assert brief.staff.cabinet == "209"
    assert brief.staff.cabinet_place == "ТМФ, кат 1"
    assert brief.staff.doctoral_mentor is True
    assert brief.staff.openalex == ["https://openalex.org/A5000000001"]
    assert brief.teaching is None
    assert brief.schedule is None
    assert brief.theses is None


def test_get_staff_with_everything() -> None:
    details = get_staff("Весна Димитрова", list(StaffInclude))

    assert details.timetable == "raspored-zimski-2026-27-W"
    assert [c.course for c in details.teaching or []] == ["Криптографија"]
    assert len(details.schedule or []) == 3
    assert details.theses is not None
    assert details.theses.bachelor.mentor == 1
    assert details.theses.bachelor.member == 1
    assert details.theses.master.president == 1
    assert details.theses.doctoral == 1
    assert [(t.kind, t.title) for t in details.theses.recent_mentored or []] == [
        ("bachelor", "Нова"),
        ("bachelor", "Стара"),
        ("doctoral", "Докторска"),
    ]
    assert [p.code for p in details.programs or []] == ["BKK23_2"]
    assert [
        (row.accreditation, row.courses) for row in details.accreditation_courses or []
    ] == [("2023", ["Криптографија"])]


def test_get_staff_unknown_name() -> None:
    details = get_staff("Непознат Човек")

    assert details.staff is None
    assert details.error


def test_schedule_tool_returns_compact_json() -> None:
    async def call() -> CallToolResult:
        result = await app.call_tool("schedule", {"staff": "Дединец"})
        assert isinstance(result, CallToolResult)
        return result

    result = anyio.run(call)
    structured = result.structured_content

    assert structured is not None
    assert structured["matched"] == {"staff": "Александра Каневче Дединец"}
    assert json.loads(result.content[0].text) == structured  # type: ignore[union-attr]


def test_an_unknown_group_offers_the_closest_ones() -> None:
    result = schedule_of(group="2 КН")
    assert result.error == "Нема група „2 КН“ во распоредот"
    assert result.suggestions is not None
    assert all("2" in name and "КН" in name for name in result.suggestions)
    assert schedule_of(group="ЏЏЏ").suggestions
    slots = [{"groups": "2г-СИИС-1, 3г-СИИС-2"}]
    for group, names in (
        ("СИИС-2", ["2г-СИИС-1", "3г-СИИС-2"]),
        ("СИИС3", ["3г-СИИС-2"]),
        ("трета година СИИС", ["3г-СИИС-2"]),
        ("СИИС третата година", ["3г-СИИС-2"]),
        ("втора година", ["2г-СИИС-1"]),
        ("четврта година СИИС", ["2г-СИИС-1", "3г-СИИС-2"]),
    ):
        unknown = _unknown_group(slots, group)
        assert unknown is not None
        assert unknown.suggestions == names
