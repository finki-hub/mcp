import logging
from collections import Counter
from collections.abc import Iterable

from app.schemas.stats import StatRow, Stats, StatsMetric
from app.schemas.thesis_search import ThesisKind
from app.tools.course import latest_full_participants_year
from app.tools.directus_lookup import find_staff
from app.tools.schedule import current_timetable
from app.utils.http_client import get_directus_items
from app.utils.theses import DEFENDED_BACHELOR, is_defended_master

logger = logging.getLogger(__name__)

# Bounded statistics over Directus, each one aggregate query grouped by
# course, staff member or year: the model gets ranked rows, never the raw
# tables. Only master's theses are counted from their rows.

DEFAULT_STATS_LIMIT = 10

# The options each metric applies.
# Directus aggregate query parameters.
_SUM = "aggregate[sum]"
_COUNT = "aggregate[count]"
_GROUP_BY = "groupBy[]"

_OPTIONS: dict[StatsMetric, set[str]] = {
    StatsMetric.TOP_COURSES: {"academic_year", "ascending"},
    StatsMetric.THESES_PER_YEAR: {"year", "kind", "staff"},
    StatsMetric.TOP_MENTORS: {"year", "kind", "ascending"},
    StatsMetric.TEACHING_LOAD: {"ascending"},
    StatsMetric.COURSES_PER_TEACHER: {"ascending"},
}

# A bachelor thesis is listed from the day it is proposed, a master's only gets
# its year with a defense date, and every dissertation is defended.
_BACHELOR_YEAR_NOTE = (
    "Кажи го ова во одговорот: дипломските се бројат според годината на "
    "пријавување, а не на одбраната."
)
_SUMMER_NOTE = (
    "Студентите сè уште не го запишале летниот семестар од {year}, па летните "
    "предмети имаат најмногу неколку запишани. Кажи дека редоследот засега важи "
    "само за зимските предмети."
)
_FULL_YEAR_NOTE = (
    "Кажи го ова во одговорот: бројките се за {year}, бидејќи студентите сè "
    "уште не го запишале летниот семестар од {newest}."
)
_BY_SUBMISSION = " (дипломските според година на пријавување)"


def _year_note(kinds: Iterable[Counter[str]]) -> str | None:
    has_bachelor = any(parts[ThesisKind.BACHELOR.value] for parts in kinds)
    return _BACHELOR_YEAR_NOTE if has_bachelor else None


def _master_counts(
    group: str, staff_id: int | None = None, year: int | None = None
) -> Counter[int]:
    """Defended master's theses, or mentorships of them, by year or mentor."""
    # Directus cannot compare the defense date, a text field, so the few hundred
    # rows are counted here.
    if group == "year" and staff_id is None:
        rows = get_directus_items(
            "master_theses", {"fields": "year,status,presented", "limit": -1}
        )
        return Counter(
            row["year"] for row in rows if row.get("year") and is_defended_master(row)
        )
    params: dict[str, str | int] = {
        "fields": f"{group},thesis.status,thesis.presented",
        "filter[role][_eq]": "mentor",
        "limit": -1,
    }
    if staff_id is not None:
        params["filter[staff][_eq]"] = staff_id
    if year is not None:
        params["filter[year][_eq]"] = year
    rows = get_directus_items("master_thesis_staff", params)
    return Counter(
        row[group]
        for row in rows
        if row.get(group) and is_defended_master(row.get("thesis") or {})
    )


def _defended_counts(
    kind: ThesisKind, group: str, staff_id: int | None = None, year: int | None = None
) -> Counter[int]:
    """Defended theses by "year", or mentorships of them by "year" or "staff"."""
    if kind == ThesisKind.MASTER:
        return _master_counts(group, staff_id, year)
    bachelor = kind == ThesisKind.BACHELOR
    params: dict[str, str | int] = {_COUNT: "id", _GROUP_BY: group, "limit": -1}
    if group == "year" and staff_id is None:
        table = "bachelor_theses" if bachelor else "doctoral_dissertations"
        if bachelor:
            params["filter[status][_eq]"] = DEFENDED_BACHELOR
    elif bachelor:
        table = "bachelor_thesis_staff"
        params["filter[role][_eq]"] = "mentor"
        params["filter[thesis][status][_eq]"] = DEFENDED_BACHELOR
        if staff_id is not None:
            params["filter[staff][_eq]"] = staff_id
    else:
        # A dissertation names its mentor itself, with no committee table.
        table = "doctoral_dissertations"
        if group == "staff":
            params[_GROUP_BY] = "mentor"
        if staff_id is not None:
            params["filter[mentor][_eq]"] = staff_id
    if year is not None:
        params["filter[year][_eq]"] = year
    field = str(params[_GROUP_BY])
    return Counter(
        {
            row[field]: _number((row.get("count") or {}).get("id"))
            for row in get_directus_items(table, params)
            if row.get(field) is not None
        }
    )


def _number(value: object) -> int:
    # Directus returns aggregates as strings (or null for an empty group).
    try:
        return round(float(str(value)))
    except TypeError, ValueError:
        return 0


def _names(collection: str) -> dict[int, str]:
    rows = get_directus_items(collection, {"fields": "id,name", "limit": -1})
    return {row["id"]: row["name"] for row in rows}


def _ranked(
    rows: list[StatRow], limit: int, *, ascending: bool = False
) -> tuple[int, list[StatRow]]:
    sign = 1 if ascending else -1
    ordered = sorted(rows, key=lambda row: (sign * row.value, row.label))
    return len(ordered), ordered[:limit]


def _enrolled_years() -> list[str]:
    # The newest academic year with any enrollment counted: the current one
    # has none until its Moodle snapshot is imported.
    rows = get_directus_items(
        "course_enrollments",
        {_SUM: "count", _GROUP_BY: "academic_year", "limit": -1},
    )
    labels = {
        row["id"]: row["label"]
        for row in get_directus_items(
            "academic_years",
            {"fields": "id,label", "limit": -1},
        )
    }
    return sorted(
        (
            labels[row["academic_year"]]
            for row in rows
            if row.get("academic_year") in labels
            and _number((row.get("sum") or {}).get("count")) > 0
        ),
        reverse=True,
    )


def _full_year() -> str | None:
    try:
        return latest_full_participants_year()
    except Exception:
        # The enrollments can still be ranked without the course catalog.
        logger.exception("Could not read the last full academic year")
        return None


def _top_courses(academic_year: str | None, limit: int, *, ascending: bool) -> Stats:
    years = _enrolled_years()
    if not years:
        return Stats(metric=StatsMetric.TOP_COURSES, error="Нема податоци за запишани.")
    if academic_year is not None and academic_year not in years:
        return Stats(
            metric=StatsMetric.TOP_COURSES,
            error=f"Нема запишани за академската година {academic_year}.",
            suggestions=years[:5],
        )
    full = _full_year()
    year = academic_year or (full if full in years else years[0])
    rows = get_directus_items(
        "course_enrollments",
        {
            _SUM: "count",
            _GROUP_BY: "course",
            "filter[academic_year][label][_eq]": year,
            "limit": -1,
        },
    )
    names = _names("courses")
    counted = [
        StatRow(label=names[row["course"]], value=value)
        for row in rows
        if row.get("course") in names
        and (value := _number((row.get("sum") or {}).get("count"))) > 0
    ]
    total, top = _ranked(counted, limit, ascending=ascending)
    note = None
    if full and year > full:
        note = _SUMMER_NOTE.format(year=year)
    elif academic_year is None and year != years[0]:
        note = _FULL_YEAR_NOTE.format(year=year, newest=years[0])
    return Stats(
        metric=StatsMetric.TOP_COURSES,
        scope=year,
        unit="запишани студенти",
        total=total,
        rows=top or None,
        note=note,
    )


def _theses_per_year(
    kind: ThesisKind | None, staff_id: int | None, year: int | None
) -> Stats:
    per_year: dict[int, Counter[str]] = {}
    for each in [kind] if kind else list(ThesisKind):
        for counted, count in _defended_counts(each, "year", staff_id).items():
            if year in (None, counted):
                per_year.setdefault(counted, Counter())[each.value] += count
    rows_out = [
        StatRow(
            # Bachelor's theses alone: the year itself says what it stands for.
            label=f"пријавени во {thesis_year}"
            if kind == ThesisKind.BACHELOR
            else str(thesis_year),
            value=sum(parts.values()),
            parts=dict(parts),
        )
        for thesis_year, parts in sorted(per_year.items(), reverse=True)
    ]
    unit = "одбранети трудови" if staff_id is None else "одбранети трудови како ментор"
    note = _year_note(per_year.values())
    return Stats(
        metric=StatsMetric.THESES_PER_YEAR,
        unit=unit + _BY_SUBMISSION if note else unit,
        total=len(rows_out),
        rows=rows_out or None,
        note=note,
    )


def _top_mentors(
    kind: ThesisKind | None, year: int | None, limit: int, *, ascending: bool
) -> Stats:
    per_staff: dict[int, Counter[str]] = {}
    for each in [kind] if kind else list(ThesisKind):
        for staff, count in _defended_counts(each, "staff", year=year).items():
            per_staff.setdefault(staff, Counter())[each.value] += count
    names = _names("staff")
    total, top = _ranked(
        [
            StatRow(label=names[staff], value=sum(parts.values()), parts=dict(parts))
            for staff, parts in per_staff.items()
            if staff in names
        ],
        limit,
        ascending=ascending,
    )
    return Stats(
        metric=StatsMetric.TOP_MENTORS,
        scope=str(year) if year is not None else "сите години",
        unit="одбранети трудови како ментор",
        total=total,
        rows=top or None,
        note=_year_note(per_staff.values()) if year is not None else None,
    )


def _teaching(metric: StatsMetric, limit: int, *, ascending: bool) -> Stats:
    """Teachers in the current timetable, by weekly hours or by courses."""
    timetable = current_timetable()
    if timetable is None:
        return Stats(metric=metric, error="Нема главен распоред.")
    rows = get_directus_items(
        "course_teaching",
        {
            _SUM: "periods",
            "aggregate[countDistinct]": "course",
            _GROUP_BY: "staff",
            "filter[timetable][_eq]": timetable["id"],
            "limit": -1,
        },
    )
    names = _names("staff")
    by_courses = metric == StatsMetric.COURSES_PER_TEACHER
    counted: list[StatRow] = []
    for row in rows:
        if row.get("staff") not in names:
            continue
        hours = _number((row.get("sum") or {}).get("periods"))
        courses = _number((row.get("countDistinct") or {}).get("course"))
        counted.append(
            StatRow(
                label=names[row["staff"]],
                value=courses if by_courses else hours,
                parts={"hours": hours} if by_courses else {"courses": courses},
            )
        )
    total, top = _ranked(counted, limit, ascending=ascending)
    return Stats(
        metric=metric,
        scope=timetable["title"],
        unit="предмети" if by_courses else "неделни часови",
        total=total,
        rows=top or None,
    )


def stats(
    metric: StatsMetric,
    *,
    academic_year: str | None = None,
    year: int | None = None,
    kind: ThesisKind | None = None,
    staff: str | None = None,
    limit: int = DEFAULT_STATS_LIMIT,
    ascending: bool = False,
) -> Stats:
    given = {
        name
        for name, value in (
            ("academic_year", academic_year),
            ("year", year),
            ("kind", kind),
            ("staff", staff.strip() if staff else None),
            ("ascending", ascending),
        )
        if value
    }
    if unused := sorted(given - _OPTIONS[metric]):
        # A filter the metric cannot apply would look applied in the answer.
        return Stats(
            metric=metric,
            error=f"{metric.value} не прима: {', '.join(unused)}.",
        )
    if metric == StatsMetric.TOP_COURSES:
        return _top_courses(academic_year, limit, ascending=ascending)
    if metric == StatsMetric.TOP_MENTORS:
        return _top_mentors(kind, year, limit, ascending=ascending)
    if metric in (StatsMetric.TEACHING_LOAD, StatsMetric.COURSES_PER_TEACHER):
        return _teaching(metric, limit, ascending=ascending)

    staff_id: int | None = None
    scope: str | None = None
    if staff and staff.strip():
        found = find_staff(staff)
        if found.record is None:
            return Stats(
                metric=metric, error=found.error, suggestions=found.suggestions
            )
        staff_id, scope = found.record["id"], found.record["name"]
    result = _theses_per_year(kind, staff_id, year)
    result.scope = scope
    return result
