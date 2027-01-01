import pytest

from app.schemas.course_details import CourseInclude
from app.schemas.query_data import QueryResult
from app.tools import course_details
from app.tools.course_details import get_course
from app.tools.directus_lookup import Found

_COLUMNS = [
    "accreditation",
    "semester",
    "in_timetable",
    "timetable_year",
    "students",
    "students_year",
    "recently_held",
    "last_classes",
]

_ALLOCATED = [
    ["2026-27-S", "Криптографија", 9, None, None],
    ["2026-27-W", "Криптографија", 4, ["Андреја Наумоски"], True],
    ["2026-27-W", "Криптографија / Безбедност", 50, ["Весна Димитрова"], False],
    ["2025-26-S", "Криптографија", 7, ["Весна Димитрова"], False],
]


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    course = {"id": 7, "name": "Криптографија"}
    asked: list[str] = []

    def query(sql: str, _url: str) -> QueryResult:
        asked.append(sql)
        if "teaching_allocations" in sql:
            return QueryResult(
                columns=["semester", "subject", "first_time", "json_agg", "bool_or"],
                rows=_ALLOCATED,
            )
        return QueryResult(
            columns=_COLUMNS,
            rows=[
                ["2023", 6, False, "2025/2026", 12, "2025/2026", True, None],
                [
                    "2018",
                    6,
                    False,
                    "2026/2027",
                    12,
                    "2025/2026",
                    True,
                    "2024/2025 летен",
                ],
            ],
        )

    monkeypatch.setattr(course_details, "find_course", lambda _: Found(record=course))
    monkeypatch.setattr(course_details, "get_directus_items", lambda *_: [course])
    monkeypatch.setattr(course_details, "query_data", query)
    return asked


def test_an_elective_says_whether_it_was_held(asked: list[str]) -> None:
    offering = get_course("крипто", [CourseInclude.CURRICULA], "postgres://x").offering

    assert offering is not None
    # Students without classes count, unless a newer timetable leaves it out.
    assert [row.held for row in offering] == [True, False]
    assert "2025/2026: 12" in offering[0].note
    assert offering[1].last_classes == "2024/2025 летен"
    assert "course_id = 7 " in asked[0]


@pytest.mark.parametrize(
    "part",
    [
        CourseInclude.TEACHING,
        CourseInclude.SCHEDULE,
        CourseInclude.ENROLLMENTS,
        CourseInclude.CURRICULA,
    ],
)
def test_a_course_gives_its_current_and_coming_allocations(
    asked: list[str], monkeypatch: pytest.MonkeyPatch, part: CourseInclude
) -> None:
    monkeypatch.setattr(course_details, "_teaching", lambda _: (None, []))
    monkeypatch.setattr(course_details, "current_timetable", lambda: None)
    monkeypatch.setattr(course_details, "skopje_today", lambda: "2027-01-01")

    course = get_course("крипто", [part], "postgres://x")

    assert course.allocation is not None
    assert [
        (row.semester, row.first_time_students, row.teachers, row.mentoring)
        for row in course.allocation
    ] == [
        ("2026/2027 летен", 9, None, None),
        ("2026/2027 зимски", 4, ["Андреја Наумоски"], True),
        ("2026/2027 зимски", 50, ["Весна Димитрова"], None),
    ]
    assert course.allocation[2].subject == "Криптографија / Безбедност"
    note = course.allocation_note or ""
    assert "Тековен семестар: 2026/2027 зимски" in note
    assert "назначени наставници за тековниот" in note
    assert "повеќе предмети заедно" in note
    assert "поранешен" not in note
    assert "c.course = 7 " in asked[-1]


def test_a_course_not_allocated_lately_gives_its_last_semester(
    asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(course_details, "skopje_today", lambda: "2028-03-01")

    course = get_course("крипто", [CourseInclude.ENROLLMENTS], "postgres://x")

    assert [row.semester for row in course.allocation or []] == ["2026/2027 летен"]
    note = course.allocation_note or ""
    assert "2027/2028 летен" in note
    assert "поранешен семестар" in note
    assert "назначени" not in note
    assert "повеќе предмети" not in note
    assert len(asked) == 1


def test_an_allocation_only_for_a_coming_semester_says_so(
    asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(course_details, "skopje_today", lambda: "2027-01-01")
    monkeypatch.setitem(globals(), "_ALLOCATED", _ALLOCATED[:1] + _ALLOCATED[3:])

    course = get_course("крипто", [CourseInclude.ENROLLMENTS], "postgres://x")

    assert [row.semester for row in course.allocation or []] == ["2026/2027 летен"]
    assert "иден семестар" in (course.allocation_note or "")
    assert len(asked) == 1


def test_a_course_without_an_allocation_has_none(
    asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setitem(globals(), "_ALLOCATED", [])

    course = get_course("крипто", [CourseInclude.ENROLLMENTS], "postgres://x")

    assert course.allocation is None
    assert course.allocation_note is None
    assert len(asked) == 1


def test_the_offering_needs_the_database_and_curricula(asked: list[str]) -> None:
    assert get_course("крипто", [CourseInclude.CURRICULA]).offering is None
    assert (
        get_course("крипто", [CourseInclude.DISCORD], "postgres://x").offering is None
    )
    assert asked == []


def test_a_failed_query_leaves_the_course_without_an_offering(
    asked: list[str], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(
        course_details, "query_data", lambda *_: QueryResult(error="no such view")
    )
    course = get_course("крипто", [CourseInclude.CURRICULA], "postgres://x")

    assert course.name == "Криптографија"
    assert course.offering is None
    assert "no such view" in caplog.text
    assert asked == []
