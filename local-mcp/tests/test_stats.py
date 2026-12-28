import anyio
import httpx
import pytest
from mcp.types import CallToolResult

from app.main import app
from app.schemas.stats import StatsMetric
from app.schemas.thesis_search import ThesisKind
from app.tools import directus_lookup, schedule
from app.tools import stats as stats_tools
from app.tools.stats import stats
from app.utils import theses

_COURSES = [
    {"id": 1, "name": "Структурно програмирање"},
    {"id": 2, "name": "Бази на податоци"},
]
_STAFF = [{"id": 24, "name": "Весна Димитрова"}, {"id": 97, "name": "Ристе Стојанов"}]
_PAST = {"presented": "2026-12-23", "status": "22. Закажана одбрана"}
_SCHEDULED = {"presented": "2026-12-28", "status": "22. Закажана одбрана"}
_FINISHED = {"presented": None, "status": "24. Магистерската е завршена."}
_IN_PROGRESS = {"presented": None, "status": "20. Одлука од ННС"}
_YEARS = [{"id": 1, "label": "2026/2027"}, {"id": 2, "label": "2025/2026"}]


def _items(collection: str, params: dict[str, str | int]) -> list[dict]:
    if collection == "course_enrollments" and params["groupBy[]"] == "academic_year":
        return [
            {"academic_year": 1, "sum": {"count": None}},
            {"academic_year": 2, "sum": {"count": "1500"}},
        ]
    if collection == "course_enrollments":
        assert params["filter[academic_year][label][_eq]"] == "2025/2026"
        return [
            {"course": 1, "sum": {"count": "877"}},
            {"course": 2, "sum": {"count": "983"}},
            {"course": 99, "sum": {"count": "5"}},
        ]
    if collection == "bachelor_theses":
        assert params["filter[status][_eq]"] == "Одбрана"
    if collection == "bachelor_thesis_staff":
        assert params["filter[thesis][status][_eq]"] == "Одбрана"
    if collection == "master_theses":
        return [
            {"year": 2026, **_PAST},
            {"year": 2026, **_FINISHED},
            {"year": 2026, **_SCHEDULED},
            {"year": None, **_IN_PROGRESS},
        ]
    if collection == "master_thesis_staff":
        assert params["filter[role][_eq]"] == "mentor"
        assert params.get("filter[staff][_eq]", 24) == 24
        return [
            {"staff": 24, "year": 2026, "thesis": thesis}
            for thesis in (_PAST, _FINISHED, _SCHEDULED, _IN_PROGRESS)
        ]
    if collection == "bachelor_theses":
        return [
            {"year": 2025, "count": {"id": "680"}},
            {"year": 2026, "count": {"id": "527"}},
        ]
    if collection == "doctoral_dissertations" and "filter[mentor][_eq]" in params:
        assert params["filter[mentor][_eq]"] == 24
        assert params["groupBy[]"] == "year"
        return [{"year": 2026, "count": {"id": "1"}}]
    if collection == "doctoral_dissertations" and params["groupBy[]"] == "year":
        return [{"year": 2026, "count": {"id": "2"}}]
    if collection == "doctoral_dissertations":
        assert "filter[role][_eq]" not in params
        return [
            {"mentor": 24, "count": {"id": "2"}},
            {"mentor": None, "count": {"id": "1"}},
        ]
    if collection == "bachelor_thesis_staff" and params["groupBy[]"] == "year":
        assert params["filter[staff][_eq]"] == 24
        return [{"year": 2026, "count": {"id": "8"}}]
    if collection == "bachelor_thesis_staff":
        return [
            {"staff": 24, "count": {"id": "9"}},
            {"staff": 97, "count": {"id": "32"}},
        ]
    if collection == "course_teaching":
        return [
            {"staff": 24, "sum": {"periods": "5"}, "countDistinct": {"course": "2"}},
            {"staff": 97, "sum": {"periods": "12"}, "countDistinct": {"course": "3"}},
        ]
    return {
        "courses": _COURSES,
        "staff": _STAFF,
        "academic_years": _YEARS,
        "timetables": [{"id": 1, "title": "raspored"}],
    }[collection]


@pytest.fixture(autouse=True)
def _data(monkeypatch: pytest.MonkeyPatch) -> None:
    for module in (directus_lookup, schedule, stats_tools):
        monkeypatch.setattr(module, "get_directus_items", _items)
    monkeypatch.setattr(
        stats_tools, "latest_full_participants_year", lambda: "2025/2026"
    )
    monkeypatch.setattr(theses, "skopje_today", lambda: "2026-12-23")


def test_top_courses_default_to_the_latest_year_with_enrollments() -> None:
    result = stats(StatsMetric.TOP_COURSES, limit=1)

    assert result.scope == "2025/2026"
    assert result.total == 2
    assert [(r.label, r.value) for r in result.rows or []] == [
        ("Бази на податоци", 983)
    ]


def test_top_courses_skip_a_year_whose_summer_semester_has_not_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(
        stats_tools, "_enrolled_years", lambda: ["2026/2027", "2025/2026"]
    )
    default = stats(StatsMetric.TOP_COURSES)

    assert default.scope == "2025/2026"
    assert default.note is not None
    assert "2026/2027" in default.note
    assert stats(StatsMetric.TOP_COURSES, academic_year="2025/2026").note is None

    monkeypatch.setattr(
        stats_tools,
        "get_directus_items",
        lambda collection, _params: (
            [{"id": 1, "name": "Структурно програмирање"}]
            if collection == "courses"
            else [{"course": 1, "sum": {"count": "1161"}}]
        ),
    )
    current = stats(StatsMetric.TOP_COURSES, academic_year="2026/2027")

    assert current.scope == "2026/2027"
    assert current.note is not None
    assert "2026/2027" in current.note


def test_top_courses_work_without_the_course_catalog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down() -> str:
        raise httpx.ConnectError("down")

    monkeypatch.setattr(stats_tools, "latest_full_participants_year", down)

    assert stats(StatsMetric.TOP_COURSES, academic_year="2025/2026").rows


def test_theses_per_year_newest_first_with_kinds() -> None:
    result = stats(StatsMetric.THESES_PER_YEAR)

    assert [(r.label, r.value, r.parts) for r in result.rows or []] == [
        ("2026", 531, {"bachelor": 527, "master": 2, "doctoral": 2}),
        ("2025", 680, {"bachelor": 680}),
    ]
    assert result.note is not None
    assert stats(StatsMetric.THESES_PER_YEAR, kind=ThesisKind.MASTER).note is None
    bachelor = stats(StatsMetric.THESES_PER_YEAR, kind=ThesisKind.BACHELOR)
    assert [r.label for r in bachelor.rows or []] == [
        "пријавени во 2026",
        "пријавени во 2025",
    ]


def test_theses_of_one_year() -> None:
    result = stats(StatsMetric.THESES_PER_YEAR, year=2026)

    assert [(r.label, r.value) for r in result.rows or []] == [("2026", 531)]


def test_theses_per_year_of_one_mentor() -> None:
    result = stats(StatsMetric.THESES_PER_YEAR, staff="Весна Димитрова")

    assert result.scope == "Весна Димитрова"
    assert result.unit == (
        "одбранети трудови како ментор (дипломските според година на пријавување)"
    )
    assert [(r.label, r.value) for r in result.rows or []] == [("2026", 11)]


def test_top_mentors_across_kinds() -> None:
    result = stats(StatsMetric.TOP_MENTORS, year=2026)

    assert result.scope == "2026"
    assert [(r.label, r.value) for r in result.rows or []] == [
        ("Ристе Стојанов", 32),
        ("Весна Димитрова", 13),
    ]
    assert result.note is not None
    assert stats(StatsMetric.TOP_MENTORS).note is None
    only_master = stats(StatsMetric.TOP_MENTORS, kind=ThesisKind.MASTER)
    assert [r.label for r in only_master.rows or []] == ["Весна Димитрова"]


def test_teaching_load_in_the_current_timetable() -> None:
    result = stats(StatsMetric.TEACHING_LOAD)

    assert result.scope == "raspored"
    assert [(r.label, r.value, r.parts) for r in result.rows or []] == [
        ("Ристе Стојанов", 12, {"courses": 3}),
        ("Весна Димитрова", 5, {"courses": 2}),
    ]


def test_teachers_by_number_of_courses() -> None:
    result = stats(StatsMetric.COURSES_PER_TEACHER, ascending=True)

    assert result.unit == "предмети"
    assert [(r.label, r.value, r.parts) for r in result.rows or []] == [
        ("Весна Димитрова", 2, {"hours": 5}),
        ("Ристе Стојанов", 3, {"hours": 12}),
    ]


def test_ascending_lists_the_smallest_first() -> None:
    result = stats(StatsMetric.TEACHING_LOAD, limit=1, ascending=True)

    assert result.total == 2
    assert [r.label for r in result.rows or []] == ["Весна Димитрова"]


def test_an_option_the_metric_cannot_apply_is_an_error() -> None:
    assert stats(StatsMetric.TOP_MENTORS, staff="Весна Димитрова").error == (
        "top_mentors не прима: staff."
    )
    assert stats(StatsMetric.THESES_PER_YEAR, academic_year="2025/2026").error
    assert stats(StatsMetric.TEACHING_LOAD, kind=ThesisKind.MASTER).error
    assert stats(StatsMetric.THESES_PER_YEAR, ascending=True).error


def test_a_year_without_enrollments_suggests_the_years_with_them() -> None:
    result = stats(StatsMetric.TOP_COURSES, academic_year="2030/2031")

    assert result.error
    assert result.suggestions == ["2025/2026"]


def test_unknown_staff_member() -> None:
    result = stats(StatsMetric.THESES_PER_YEAR, staff="Непознат Човек")

    assert result.error
    assert result.rows is None


def test_stats_tool_returns_structured_content() -> None:
    async def call() -> CallToolResult:
        result = await app.call_tool("stats", {"metric": "teaching_load", "limit": 1})
        assert isinstance(result, CallToolResult)
        return result

    structured = anyio.run(call).structured_content

    assert structured is not None
    assert structured["rows"] == [
        {"label": "Ристе Стојанов", "value": 12, "parts": {"courses": 3}},
    ]
