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


@pytest.fixture
def asked(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    course = {"id": 7, "name": "Криптографија"}
    asked: list[str] = []

    def query(sql: str, _url: str) -> QueryResult:
        asked.append(sql)
        if "teaching_allocations" in sql:
            return QueryResult(
                columns=["label", "term", "first_time", "json_agg"],
                rows=[["2026/2027", "winter", 4, ["Андреја Наумоски"]]],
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
    [CourseInclude.TEACHING, CourseInclude.ENROLLMENTS, CourseInclude.CURRICULA],
)
def test_a_course_gives_its_newest_allocation(
    asked: list[str], monkeypatch: pytest.MonkeyPatch, part: CourseInclude
) -> None:
    monkeypatch.setattr(course_details, "_teaching", lambda _: (None, []))

    allocation = get_course("крипто", [part], "postgres://x").allocation

    assert allocation is not None
    assert allocation.semester == "2026/2027 зимски"
    assert allocation.teachers == ["Андреја Наумоски"]
    assert allocation.first_time_students == 4
    assert "c.course = 7 " in asked[-1]


def test_a_course_without_an_allocation_has_none(
    asked: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        course_details, "query_data", lambda *_: QueryResult(columns=[], rows=[])
    )

    course = get_course("крипто", [CourseInclude.ENROLLMENTS], "postgres://x")

    assert course.allocation is None
    assert asked == []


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
