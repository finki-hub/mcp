from collections import defaultdict

from app.schemas.course_details import CourseYearTeachers
from app.schemas.staff_details import CourseYears
from app.utils.http_client import get_directus_items

# Who taught what in every academic year: from the timetables, and in the
# years they leave the course out from course_past_teaching, today's
# professors that Directus finds in the course's Moodle page. They may have
# been assistants then, so those years give no role.


COURSE_NOTE = (
    "`probable_teachers` се веројатни наставници според страницата на предметот на "
    "Moodle, со непозната улога. Кажи дека се веројатни."
)
STAFF_NOTE = (
    "`probable_years` се веројатни години според страницата на предметот на Moodle. "
    "Кажи дека се веројатни."
)


def _name(row: dict, field: str, key: str = "name") -> str | None:
    value = row.get(field)
    return value.get(key) if isinstance(value, dict) else None


def _taught(where: str, record_id: int, other: str) -> list[tuple[str, str, str]]:
    """(year, name of the other side, role) from the timetables."""
    rows = get_directus_items(
        "course_teaching",
        {
            "fields": f"role,{other}.name,timetable.academic_year.label",
            f"filter[{where}][_eq]": record_id,
            "limit": -1,
        },
    )
    return [
        (year, name, row["role"])
        for row in rows
        if (year := _name(row.get("timetable") or {}, "academic_year", "label"))
        and (name := _name(row, other))
    ]


def _inferred(where: str, record_id: int, other: str) -> list[tuple[str, str]]:
    """(year, name of the other side) from the Moodle pages."""
    rows = get_directus_items(
        "course_past_teaching",
        {
            "fields": f"{other}.name,academic_year.label",
            f"filter[{where}][_eq]": record_id,
            "limit": -1,
        },
    )
    return [
        (year, name)
        for row in rows
        if (year := _name(row, "academic_year", "label"))
        and (name := _name(row, other))
    ]


def _spans(years: set[str]) -> list[str] | None:
    """The years with those in a row joined, the newest first."""
    spans: list[tuple[str, str]] = []
    for year in sorted(years):
        # "2015/2016" follows a year that ends in 2015.
        if spans and spans[-1][1].endswith(year[:4]):
            spans[-1] = (spans[-1][0], year)
        else:
            spans.append((year, year))
    return [
        first if first == last else f"{first} - {last}"
        for first, last in reversed(spans)
    ] or None


def course_history(course_id: int) -> list[CourseYearTeachers] | None:
    roles: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    for year, name, role in _taught("course", course_id, "staff"):
        roles[year][role].add(name)
    history = [
        CourseYearTeachers(
            year=year,
            professors=sorted(names["professor"]) or None,
            assistants=sorted(names["assistant"]) or None,
        )
        for year, names in roles.items()
    ]
    inferred: dict[str, set[str]] = defaultdict(set)
    for year, name in _inferred("course", course_id, "staff"):
        if year not in roles:
            inferred[year].add(name)
    history += [
        CourseYearTeachers(year=year, probable_teachers=sorted(names))
        for year, names in inferred.items()
    ]
    return sorted(history, key=lambda row: row.year, reverse=True) or None


def staff_history(staff_id: int) -> list[CourseYears] | None:
    taught: dict[str, set[str]] = defaultdict(set)
    for year, name, _role in _taught("staff", staff_id, "course"):
        taught[name].add(year)
    inferred: dict[str, set[str]] = defaultdict(set)
    for year, name in _inferred("staff", staff_id, "course"):
        inferred[name].add(year)
    return [
        CourseYears(
            course=course,
            years=_spans(taught.get(course, set())),
            probable_years=_spans(inferred.get(course, set())),
        )
        for course in sorted({*taught, *inferred})
    ] or None
