from datetime import date, datetime
from typing import Final
from zoneinfo import ZoneInfo

from app.schemas.exam import Exam, ExamPage
from app.tools.directus_lookup import find_course
from app.utils.http_client import get_directus_items
from app.utils.pagination import paginate
from app.utils.query_matcher import transliterate_and_normalize

# The exams the Excel schedules of the exam sessions list, as Directus
# imports them: one row per exam with its date, time and rooms, or held by
# arrangement.

DEFAULT_EXAM_LIMIT: Final = 30

_SKOPJE: Final = ZoneInfo("Europe/Skopje")
_FIELDS: Final = (
    "session.name,title,date,starts,ends,rooms,by_arrangement,courses.course.name"
)


def _exam(row: dict) -> Exam:
    courses = sorted(
        {
            link["course"]["name"]
            for link in row.get("courses") or []
            if isinstance(link, dict) and isinstance(link.get("course"), dict)
        }
    )
    return Exam(
        session=row["session"]["name"],
        title=row["title"],
        courses=courses or None,
        date=row.get("date"),
        starts=row.get("starts"),
        ends=row.get("ends"),
        rooms=row.get("rooms"),
        by_arrangement=bool(row.get("by_arrangement")),
    )


def _ordered(exams: list[Exam]) -> list[Exam]:
    """The newest session first; in a session by date and time, then the
    exams by arrangement."""
    latest: dict[str, str] = {}
    for exam in exams:
        latest[exam.session] = max(latest.get(exam.session, ""), exam.date or "")
    in_session = sorted(
        exams,
        key=lambda exam: (
            exam.by_arrangement,
            exam.date or "",
            exam.starts or "",
            exam.title,
        ),
    )
    # A stable sort keeps each session's order.
    return sorted(
        in_session,
        key=lambda exam: (latest[exam.session], exam.session),
        reverse=True,
    )


def _newest_session(exams: list[Exam]) -> list[Exam]:
    if not exams:
        return exams
    newest = _ordered(exams)[0].session
    return [exam for exam in exams if exam.session == newest]


def list_exams(
    *,
    course: str | None = None,
    session: str | None = None,
    upcoming: bool = False,
    today: date | None = None,
    limit: int = DEFAULT_EXAM_LIMIT,
    offset: int = 0,
) -> ExamPage:
    params: dict[str, str | int] = {"fields": _FIELDS, "limit": -1}
    matched: str | None = None
    if course and course.strip():
        found = find_course(course.strip())
        if found.record is None:
            return ExamPage(
                total=0,
                truncated=False,
                error=found.error,
                suggestions=found.suggestions,
            )
        matched = found.record["name"]
        params["filter[courses][course][_eq]"] = found.record["id"]

    exams = [_exam(row) for row in get_directus_items("exams", params)]
    # Every word of `session` in the session's name, in any order.
    wanted_session = transliterate_and_normalize(session).split() if session else []
    if wanted_session:
        exams = [
            exam
            for exam in exams
            if all(
                word in transliterate_and_normalize(exam.session)
                for word in wanted_session
            )
        ]
    if upcoming:
        start = (today or datetime.now(_SKOPJE).date()).isoformat()
        exams = [exam for exam in exams if exam.date is not None and exam.date >= start]
    elif matched is None and not wanted_session:
        # Without a course or a session, the newest session's schedule.
        exams = _newest_session(exams)

    page = paginate(_ordered(exams), limit=limit, offset=offset)
    return ExamPage(
        total=page.total,
        truncated=page.truncated,
        note=page.note,
        items=page.items,
        course=matched,
    )
