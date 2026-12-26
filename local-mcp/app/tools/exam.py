from datetime import date, datetime
from typing import Final
from zoneinfo import ZoneInfo

from app.schemas.exam import Exam, ExamPage, ExamRoom
from app.tools.directus_lookup import find_course
from app.utils.http_client import EXAMS_CACHE_TTL, get_directus_items
from app.utils.pagination import paginate
from app.utils.query_matcher import normalized_words

# The exams the Excel schedules of the exam sessions list, as Directus
# imports them: one row per exam with its date, time and rooms, or held by
# arrangement. An exam with a date but no time is one the faculty took out of
# the schedule's table without giving it a new slot.

DEFAULT_EXAM_LIMIT: Final = 30
_SUGGESTED_SESSIONS: Final = 5
# Sorts after every time of a day.
_NO_TIME: Final = "99:99"
_UNPLACED_NOTE: Final = (
    "Распоредот го наведува на овој ден надвор од табелата: времето и "
    "просторијата сè уште не се објавени, а и денот може да се промени"
)

_SKOPJE: Final = ZoneInfo("Europe/Skopje")
# The months a session is called by. It runs past them: the January one ends in
# February and the September one starts in August.
_SESSION_MONTHS: Final = {1: "Јануари", 6: "Јуни", 9: "Септември"}
# A shorter period asks for a day or a week, not for the month.
_MIN_MONTH_DAYS: Final = 20
_FIRST_MONTH: Final = 10
_FIELDS: Final = (
    "session.name,title,date,starts,ends,rooms,by_arrangement,"
    "courses.course.id,courses.course.name,"
    "room_links.room.name,room_links.room.location,room_links.room.floor"
)


def _text(value: object) -> str | None:
    return None if value is None or str(value).strip() == "" else str(value).strip()


def _matched_rooms(row: dict) -> list[ExamRoom] | None:
    rooms = {
        (room["name"], _text(room.get("location")), _text(room.get("floor")))
        for link in row.get("room_links") or []
        if isinstance(link, dict)
        and isinstance(room := link.get("room"), dict)
        and _text(room.get("name"))
    }
    return [
        ExamRoom(name=name, location=location, floor=floor)
        for name, location, floor in sorted(rooms, key=lambda r: (r[1] or "", r[0]))
    ] or None


def _exam(row: dict) -> Exam:
    courses = sorted(
        {
            link["course"]["name"]
            for link in row.get("courses") or []
            if isinstance(link, dict) and isinstance(link.get("course"), dict)
        }
    )
    arranged = bool(row.get("by_arrangement"))
    unplaced = not arranged and bool(row.get("date")) and not row.get("starts")
    return Exam(
        session=row["session"]["name"],
        title=row["title"],
        courses=courses or None,
        date=row.get("date"),
        starts=row.get("starts"),
        ends=row.get("ends"),
        rooms=row.get("rooms"),
        matched_rooms=_matched_rooms(row),
        by_arrangement=arranged,
        note=_UNPLACED_NOTE if unplaced else None,
    )


def _latest_dates(rows: list[dict]) -> dict[str, str]:
    """The last exam date of every session, which orders the sessions."""
    latest: dict[str, str] = {}
    for row in rows:
        name = row["session"]["name"]
        latest[name] = max(latest.get(name, ""), row.get("date") or "")
    return latest


def _links(row: dict, course_id: int) -> bool:
    return any(
        isinstance(link, dict)
        and isinstance(link.get("course"), dict)
        and link["course"].get("id") == course_id
        for link in row.get("courses") or []
    )


def _ordered(exams: list[Exam], latest: dict[str, str]) -> list[Exam]:
    """The newest session first; in a session by date and time, then the
    exams by arrangement."""
    in_session = sorted(
        exams,
        key=lambda exam: (
            exam.by_arrangement,
            exam.date or "",
            exam.starts or _NO_TIME,
            exam.title,
        ),
    )
    # A stable sort keeps each session's order.
    return sorted(
        in_session,
        key=lambda exam: (latest.get(exam.session, ""), exam.session),
        reverse=True,
    )


def _session_note(
    exams: list[Exam], date_from: date | None, date_to: date | None
) -> str | None:
    """Where else to look, when a course is asked about for a month a session is
    called by, but that session's exam is held outside the month."""
    if date_from is None or date_to is None:
        return None
    month = (date_from.year, date_from.month)
    label = _SESSION_MONTHS.get(date_from.month)
    if (
        label is None
        or (date_to.year, date_to.month) != month
        or (date_to - date_from).days < _MIN_MONTH_DAYS
    ):
        return None
    first_year = date_from.year - (date_from.month < _FIRST_MONTH)
    session = f"{first_year}/{first_year + 1} {label}"
    held = [exam for exam in exams if exam.session == session and exam.date]
    days = {exam.date for exam in held if exam.date}
    outside = sorted(day for day in days if not day.startswith(f"{date_from:%Y-%m}"))
    if not outside:
        return None
    unplaced = {exam.date for exam in held if exam.note}
    named = ", ".join(
        f"{day} (денот може да се промени)" if day in unplaced else day
        for day in outside
    )
    if len(outside) < len(days):
        return (
            f"Во испитната сесија „{session}“ предметот има испит и на "
            f"{named}, надвор од овој месец. Кажи го и него."
        )
    return (
        f"Испитот во испитната сесија „{session}“ не е во овој месец, туку на "
        f"{named}. Кажи го и него; термините овде, ако ги има, се од "
        f"друга сесија."
    )


def list_exams(
    *,
    course: str | None = None,
    session: str | None = None,
    upcoming: bool = False,
    date_from: date | None = None,
    date_to: date | None = None,
    today: date | None = None,
    limit: int = DEFAULT_EXAM_LIMIT,
    offset: int = 0,
) -> ExamPage:
    if date_from is not None and date_to is not None and date_from > date_to:
        return ExamPage(total=0, truncated=False, error="`date_from` е по `date_to`")
    matched: str | None = None
    course_id: int | None = None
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
        course_id = found.record["id"]

    # The whole collection (cached), so that the sessions are ordered by all
    # of their exams and not only by those of one course.
    rows = get_directus_items(
        "exams",
        {"fields": _FIELDS, "limit": -1, "sort": "id"},
        ttl=EXAMS_CACHE_TTL,
    )
    latest = _latest_dates(rows)
    if course_id is not None:
        rows = [row for row in rows if _links(row, course_id)]

    exams = [_exam(row) for row in rows]
    # Every word of `session` in a word of the session's name, in any order.
    wanted_session = normalized_words(session) if session else []
    missing: str | None = None
    held_in: list[str] | None = None
    if wanted_session:
        sessions = {exam.session for exam in exams}
        exams = [
            exam
            for exam in exams
            if all(
                any(word in name_word for name_word in normalized_words(exam.session))
                for word in wanted_session
            )
        ]
        if not exams:
            of_course = f" по „{matched}“" if matched else ""
            missing = f"Нема испити{of_course} во сесија „{session}“"
            held_in = sorted(
                sessions, key=lambda name: (latest[name], name), reverse=True
            )[:_SUGGESTED_SESSIONS]
    if upcoming:
        start = (today or datetime.now(_SKOPJE).date()).isoformat()
        exams = [exam for exam in exams if exam.date is not None and exam.date >= start]
    session_note = (
        _session_note(exams, date_from, date_to) if course_id is not None else None
    )
    if date_from is not None:
        exams = [e for e in exams if e.date and e.date >= date_from.isoformat()]
    if date_to is not None:
        exams = [e for e in exams if e.date and e.date <= date_to.isoformat()]
    if (
        not upcoming
        and matched is None
        and not wanted_session
        and date_from is None
        and date_to is None
        and latest
    ):
        # Without a course, a session or dates, the newest session's schedule.
        newest = max(latest, key=lambda name: (latest[name], name))
        exams = [exam for exam in exams if exam.session == newest]

    # Upcoming exams and those of given days by date, across sessions.
    by_date = upcoming or date_from is not None or date_to is not None
    ordered = (
        sorted(
            exams,
            key=lambda exam: (exam.date or "", exam.starts or _NO_TIME, exam.title),
        )
        if by_date
        else _ordered(exams, latest)
    )
    page = paginate(ordered, limit=limit, offset=offset)
    return ExamPage(
        total=page.total,
        truncated=page.truncated,
        note=" ".join(note for note in (session_note, page.note) if note) or None,
        items=page.items,
        course=matched,
        error=missing,
        suggestions=held_in,
    )
