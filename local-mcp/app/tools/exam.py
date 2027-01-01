import re
from datetime import date, datetime, timedelta
from typing import Final
from zoneinfo import ZoneInfo

from app.schemas.course import AccreditationYear, StudyProgram
from app.schemas.exam import Exam, ExamChange, ExamPage, ExamRoom, SimilarExam
from app.schemas.session import ComingExamSession
from app.tools.course import program_course_statuses
from app.tools.directus_lookup import find_course, former_course_names
from app.tools.prerequisites import name_key
from app.tools.room_aliases import door_names
from app.tools.session import coming_unpublished
from app.tools.similar_exams import similar_exams
from app.utils.http_client import EXAMS_CACHE_TTL, get_directus_items
from app.utils.pagination import paginate
from app.utils.query_matcher import normalized_words
from app.utils.weekdays import weekday_name

# The exams the Excel schedules of the exam sessions list, as Directus
# imports them: one row per exam with its date, time and rooms, or held by
# arrangement. An exam with a date but no time is one the faculty took out of
# the schedule's table without giving it a new slot.

DEFAULT_EXAM_LIMIT: Final = 30
_SUGGESTED_SESSIONS: Final = 5
_MIDTERMS: Final = {
    "Зимски": "само во зимскиот семестар (зимските колоквиумски недели)",
    "Летен": "само во летниот семестар (летните колоквиумски недели)",
}
_MIDTERM: Final = "колоквиум"
_ABSENT_NOTE: Final = "Распоредот е објавен и предметот го нема во него"
# Without "no link" a model makes one up after those of the other sessions.
_UNPUBLISHED_NOTE: Final = (
    "Распоредот уште не е објавен и линк до него нема; предметот неодамна имал "
    "испит во ваква сесија"
)
_UNPUBLISHED_PROGRAM_NOTE: Final = "Распоредот уште не е објавен и линк до него нема"
_OLDER_NOTE: Final = (
    "Дадени се испитите од {year} наваму. Има и постари, од {oldest}: за нив "
    "побарај со `session`, на пр. „{oldest}“."
)
# The sessions of about the last academic year show when a course has exams.
_RECENT_DAYS: Final = 500
# Sorts after every time of a day.
_NO_TIME: Final = "99:99"
_UNPLACED_NOTE: Final = (
    "Распоредот го наведува на овој ден надвор од табелата: времето и "
    "просторијата сè уште не се објавени, а и денот може да се промени"
)
# FINKI marks a slot of the English-taught group with "(INT)" or "INT", or only
# writes its title in English ("Mathematics 1").
_INTERNATIONAL_MARK: Final = re.compile(r"\bINT\b")
_CYRILLIC: Final = re.compile(r"[\u0400-\u04ff]")
_INTERNATIONAL_NOTE: Final = (
    "Овој термин е само за интернационалната група (INT), која слуша на англиски"
)

_SKOPJE: Final = ZoneInfo("Europe/Skopje")
# The months a session is called by. It runs past them: the January one ends in
# February and the September one starts in August.
_SESSION_MONTHS: Final = {1: "Јануари", 6: "Јуни", 9: "Септември"}
# A shorter period asks for a day or a week, not for the month.
_MIN_MONTH_DAYS: Final = 20
_FIRST_MONTH: Final = 10
_FIELDS: Final = (
    "session.name,title,date,starts,ends,rooms,by_arrangement,course_match,"
    "courses.course.id,courses.course.name,"
    "room_links.room.name,room_links.room.location,room_links.room.floor"
)

_CHANGE_FIELDS: Final = (
    "session.name,kind,title,date_before,starts_before,ends_before,rooms_before,"
    "date,starts,ends,rooms,changed_at,courses.course.id,courses.course.name"
)
_SEMESTER_RE: Final = re.compile(r"\s*\(сем\. \d+\)")
_EXAM_SESSION: Final = ("сеси", "испит", "рок")
_JANUARY: Final = "јануари"
_JUNE: Final = "јуни"
_SEPTEMBER: Final = "септември"
_SESSION_STEMS: Final = {
    "јануар": _JANUARY,
    "јунск": _JUNE,
    "септемвр": _SEPTEMBER,
    "зимск": "зимски",
    "летн": "летен",
    "прв": "прв",
    "втор": "втор",
    "колок": "колоквиум",
}
_EXAM_SESSION_STEMS: Final = {
    "зимск": _JANUARY,
    "летн": _JUNE,
    "летен": _JUNE,
    "есенск": _SEPTEMBER,
    "прв": _JANUARY,
    "втор": _JUNE,
    "трет": _SEPTEMBER,
}
_NO_CHANGES_NOTE: Final = "Нема забележани промени во распоредот"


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


def _is_international(title: str, courses: list[str]) -> bool:
    if _INTERNATIONAL_MARK.search(title):
        return True
    # A course whose own name is in English says nothing about the group.
    return not _CYRILLIC.search(title) and any(map(_CYRILLIC.search, courses))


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
    notes = [
        note
        for note, applies in (
            (_UNPLACED_NOTE, unplaced),
            (_INTERNATIONAL_NOTE, _is_international(row["title"], courses)),
        )
        if applies
    ]
    day = row.get("date")
    return Exam(
        session=row["session"]["name"],
        title=row["title"],
        courses=courses or None,
        date=day,
        day=weekday_name(date.fromisoformat(day)) if day else None,
        starts=row.get("starts"),
        ends=row.get("ends"),
        rooms=door_names(row.get("rooms")),
        matched_rooms=_matched_rooms(row),
        by_arrangement=arranged,
        note=". ".join(notes) or None,
    )


def _course_ids(row: dict) -> set[int]:
    return {link["course"]["id"] for link in row["courses"] if link.get("course")}


def _is_mandatory(status: str) -> bool:
    return status.startswith("задолж")


def _course_statuses(row: dict, statuses: dict[str, str]) -> list[str]:
    """The statuses of the row's courses that are in the program."""
    return [
        # The semester is a detail of the program, not of the exam.
        _SEMESTER_RE.sub("", status)
        for link in row.get("courses") or []
        if isinstance(link, dict)
        and isinstance(link.get("course"), dict)
        and (status := statuses.get(name_key(link["course"].get("name") or "")))
    ]


def _of_program(rows: list[dict], statuses: dict[str, str]) -> list[Exam]:
    """The exams of a program's courses, with the status of the course in it."""
    return [
        # One slot may serve several courses: a mandatory one counts most.
        _exam(row).model_copy(update={"program_status": max(found, key=_is_mandatory)})
        for row in rows
        if (found := _course_statuses(row, statuses))
    ]


def _slot(row: dict, suffix: str = "") -> str:
    """ "2027-02-02, 08:00-14:00, 117" """
    day = row.get(f"date{suffix}")
    if not day:
        return "по договор"
    starts, ends = row.get(f"starts{suffix}"), row.get(f"ends{suffix}")
    time = f"{starts}-{ends}" if starts else "времето не е објавено"
    return ", ".join(filter(None, (day, time, door_names(row.get(f"rooms{suffix}")))))


def _what_changed(row: dict) -> str:
    if row["kind"] != "changed":
        return "додаден термин" if row["kind"] == "added" else "отстранет термин"
    rooms, rooms_before = (
        {room.strip() for room in (row.get(field) or "").split(",")}
        for field in ("rooms", "rooms_before")
    )
    if rooms == rooms_before:
        return "сменет термин"
    moved = any(
        row.get(field) != row.get(f"{field}_before")
        for field in ("date", "starts", "ends")
    )
    return "сменети термин и простории" if moved else "сменети простории"


def _slot_key(row: dict, suffix: str = "") -> tuple[object, ...]:
    rooms = (row.get(f"rooms{suffix}") or "").split(",")
    return (
        *(row.get(f"{field}{suffix}") for field in ("date", "starts", "ends")),
        frozenset(room.strip() for room in rooms),
    )


def _follows(earlier: dict, later: dict) -> bool:
    """The later change starts from the slot the earlier one left."""
    if earlier["kind"] == "removed":
        # Back in its old slot, perhaps under a new name.
        return later["kind"] == "added" and _slot_key(later) == _slot_key(
            earlier, "_before"
        )
    return later["kind"] != "added" and _slot_key(earlier) == _slot_key(
        later, "_before"
    )


def _joined(earlier: dict, later: dict) -> dict | None:
    """One change from the slot before the earlier to the slot after the later,
    or none when nothing is different in the end."""
    was_added, is_removed = earlier["kind"] == "added", later["kind"] == "removed"
    before = {key: earlier[key] for key in earlier if key.endswith("_before")}
    row = {**later, **before}
    if was_added and is_removed:
        return None
    if was_added or is_removed:
        return {**row, "kind": "added" if was_added else "removed"}
    if _slot_key(row) == _slot_key(row, "_before"):
        return None
    return {**row, "kind": "changed"}


def _net_changes(rows: list[dict]) -> list[dict]:
    """The rows, the newest first, with the changes of one exam joined: a slot
    added and later removed again is no change."""
    net: list[dict] = []
    # The oldest first; of one schedule, a removed slot before an added one.
    for row in sorted(rows, key=lambda r: (r["changed_at"], r["kind"] == "added")):
        earlier = next(
            (
                other
                for other in net
                if other["session"]["name"] == row["session"]["name"]
                and _course_ids(other) & _course_ids(row)
                and _follows(other, row)
            ),
            None,
        )
        joined: dict | None = row
        if earlier is not None:
            net.remove(earlier)
            joined = _joined(earlier, row)
        if joined is not None:
            net.append(joined)
    return sorted(net, key=lambda row: row["changed_at"], reverse=True)


def _change(row: dict) -> ExamChange:
    kind = row["kind"]
    changed_at = datetime.fromisoformat(row["changed_at"])
    return ExamChange(
        session=row["session"]["name"],
        title=row["title"],
        changed_on=changed_at.astimezone(_SKOPJE).date().isoformat(),
        change=_what_changed(row),
        before=None if kind == "added" else _slot(row, "_before"),
        after=None if kind == "removed" else _slot(row),
    )


def _change_rows() -> list[dict]:
    return get_directus_items(
        "exam_changes",
        {"fields": _CHANGE_FIELDS, "limit": -1, "sort": "-changed_at,title,kind"},
        ttl=EXAMS_CACHE_TTL,
    )


def _changes(
    latest: dict[str, str],
    course_id: int | None,
    words: list[str],
    today: str,
    statuses: dict[str, str] | None = None,
) -> list[ExamChange]:
    """What new versions of the schedules changed, the newest first: in the
    named sessions, or in those not over yet."""
    rows = [row for row in _change_rows() if row.get("courses")]
    if statuses is not None:
        rows = [row for row in rows if _course_statuses(row, statuses)]
    if course_id is not None:
        rows = [row for row in rows if _links(row, course_id)]
    return [
        _change(row)
        for row in _net_changes(rows)
        if _names_session(row["session"]["name"], words)
        and (words or latest.get(row["session"]["name"], "") >= today)
    ]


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


def _session_exams_outside(
    exams: list[Exam], date_from: date | None, date_to: date | None
) -> list[Exam]:
    """A course's exams in the session called by the month asked for, but held
    outside that month."""
    if date_from is None or date_to is None:
        return []
    month = (date_from.year, date_from.month)
    label = _SESSION_MONTHS.get(date_from.month)
    if (
        label is None
        or (date_to.year, date_to.month) != month
        or (date_to - date_from).days < _MIN_MONTH_DAYS
    ):
        return []
    first_year = date_from.year - (date_from.month < _FIRST_MONTH)
    session = f"{first_year}/{first_year + 1} {label}"
    return [
        exam
        for exam in exams
        if exam.session == session
        and exam.date
        and not exam.date.startswith(date_from.strftime("%Y-%m"))
    ]


def _recent_years(exams: list[Exam], today: str) -> tuple[list[Exam], str | None]:
    """A course's exams of this and the last academic year, and a note when it
    has older ones. A course with only older ones keeps them all."""
    day = date.fromisoformat(today)
    first_year = day.year - (day.month < _FIRST_MONTH) - 1
    recent = [exam for exam in exams if exam.session >= str(first_year)]
    if not recent or len(recent) == len(exams):
        return exams, None
    oldest = min(exam.session for exam in exams).partition(" ")[0]
    return recent, _OLDER_NOTE.format(
        year=f"{first_year}/{first_year + 1}", oldest=oldest
    )


def _held_note(exams: list[Exam], held: list[str], today: str) -> str | None:
    """Which of a course's listed exams are today or later, when some are.

    The newest session comes first, so its coming exam reads as the last one
    held. `held` are the days of all the course's past exams, listed or not.
    """
    days = sorted({exam.date for exam in exams if exam.date and exam.date >= today})
    if not days:
        return None
    coming = [day for day in days if day > today]
    notes = [f"Денес е {today}."]
    if today in days:
        notes.append("Има испит денес.")
    if coming:
        notes.append(f"Сè уште не се одржани испитите на: {', '.join(coming)}.")
    if held:
        notes.append(f"Последниот одржан пред денес е на {max(held)}.")
    return " ".join(notes)


def _session_words(session: str) -> list[str]:
    """The words of an asked session as the schedules write them.

    "Јануарска сесија" and "вторите колоквиуми" are "Јануари" and "Втор
    Колоквиум". Of the exam sessions the calendar's order and the season are told
    by the month, as the season alone names the midterms.
    """
    asked = normalized_words(session)
    midterms = any(word.startswith("колок") for word in asked)
    exams = not midterms and any(word.startswith(_EXAM_SESSION) for word in asked)
    names = _SESSION_STEMS | (_EXAM_SESSION_STEMS if exams else {})
    return [
        next((name for stem, name in names.items() if word.startswith(stem)), word)
        for word in asked
        if not word.startswith((*_EXAM_SESSION, "недел"))
    ]


def _names_session(name: str, words: list[str]) -> bool:
    """Every word in a word of the session's name, in any order."""
    return all(
        any(word in name_word for name_word in normalized_words(name)) for word in words
    )


def _arranged(
    schedule: list[dict],
    exams: list[Exam],
    days: tuple[date | None, date | None],
) -> list[Exam]:
    """A course's exams by arrangement in the sessions held on the asked days.

    They have no day of their own, so asking for the coming exams left them out
    and the course seemed to have none.
    """
    first, last = (day.isoformat() if day else None for day in days)
    held: dict[str, list[str]] = {}
    for row in schedule:
        if row.get("date"):
            held.setdefault(row["session"]["name"], []).append(row["date"])
    return [
        exam
        for exam in exams
        if exam.by_arrangement
        and exam.date is None
        and (session := held.get(exam.session))
        and (first is None or max(session) >= first)
        and (last is None or min(session) <= last)
    ]


def _known_words(names: set[str], words: list[str]) -> list[str]:
    """The asked words some session's name has: „сесија“ narrows nothing."""
    return [word for word in words if any(_names_session(n, [word]) for n in names)]


def _recent_kinds(exams: list[Exam], latest: dict[str, str], today: str) -> set[str]:
    """The kinds of sessions a course has had exams in lately."""
    since = (date.fromisoformat(today) - timedelta(_RECENT_DAYS)).isoformat()
    # "2025/2026 Летен - Втор Колоквиум": what follows the year. By the
    # session's days, since an exam by arrangement has none of its own.
    return {
        exam.session.partition(" ")[2]
        for exam in exams
        if latest.get(exam.session, "") >= since
    }


def _midterm_semester(kinds: set[str]) -> str | None:
    """The one semester a course has its midterms in ("Летен"), if it is one."""
    semesters = {kind.partition(" - ")[0] for kind in kinds if "Колоквиум" in kind}
    if len(semesters) != 1:
        return None
    semester = semesters.pop()
    return semester if semester in _MIDTERMS else None


def _absent(
    schedule: list[dict], exams: list[Exam], names: list[str], today: str
) -> list[ComingExamSession]:
    """The named coming schedules that do not have a course.

    An exam whose title was not matched to a course may still be the asked one.
    """
    its_own = {exam.session for exam in exams}
    rows: list[ComingExamSession] = []
    for name in names:
        held = [row for row in schedule if row["session"]["name"] == name]
        days = [row["date"] for row in held if row.get("date")]
        if name in its_own or not days or max(days) < today:
            continue
        unmatched = sorted({row["title"] for row in held if not _exam(row).courses})
        rows.append(
            ComingExamSession(
                session=name,
                starts=min(days),
                ends=max(days),
                note=_ABSENT_NOTE
                + (
                    f"; испити без препознаен предмет: {', '.join(unmatched)}"
                    if unmatched
                    else ""
                ),
            )
        )
    return rows


def _unmatched_note(schedule: list[dict], exams: list[Exam]) -> str | None:
    """The exams of the listed sessions that may be of the program too."""
    listed = {exam.session for exam in exams}
    titles = sorted(
        {
            row["title"]
            for row in schedule
            if row["session"]["name"] in listed and not _exam(row).courses
        }
    )
    if not titles:
        return None
    return (
        f"Испити без препознаен предмет, можеби и на програмата: {', '.join(titles)}."
    )


def _midterms_apart(
    schedule: list[dict], exams: list[Exam], words: list[str], today: str
) -> str | None:
    """Where the coming midterms are, when only an exam session was asked for.

    "Колоквиуми во јануари" was looked up as the January session, and its exams
    were then given as midterms.
    """
    if _MIDTERM in words or not any((exam.date or "") >= today for exam in exams):
        return None
    days: dict[str, list[str]] = {}
    for row in schedule:
        name = row["session"]["name"]
        if _MIDTERM in name.casefold() and (row.get("date") or "") >= today:
            days.setdefault(name, []).append(row["date"])
    if not days:
        return None
    weeks = ", ".join(
        f"„{name}“ ({min(held)} до {max(held)})" for name, held in days.items()
    )
    return (
        f"Ова се испити, не колоквиуми. Претстојните колоквиуми се во сесија {weeks}."
    )


def _program_coming(
    exams: list[Exam],
    latest: dict[str, str],
    asked: list[str],
    days: tuple[date | None, date | None],
    today: str,
) -> list[ComingExamSession]:
    """The coming sessions without a schedule in which a program has exams."""
    known = {*latest, *(item.session for item in coming_unpublished(today))}
    kinds = _recent_kinds(exams, latest, today)
    first, last = (day.isoformat() if day else None for day in days)
    return [
        item.model_copy(update={"note": _UNPUBLISHED_PROGRAM_NOTE})
        for item in _unpublished(kinds, latest, _known_words(known, asked), today)
        if (first is None or item.ends >= first)
        and (last is None or item.starts <= last)
    ]


def _unpublished(
    kinds: set[str], latest: dict[str, str], words: list[str], today: str
) -> list[ComingExamSession]:
    """The coming sessions without a schedule in which a course has an exam.

    A summer course has no midterm in January, which its exams of last year show
    and the calendar does not.
    """
    days: dict[str, tuple[str, str]] = {}
    for item in coming_unpublished(today) if kinds else []:
        if (
            item.session.partition(" ")[2] in kinds
            and item.session not in latest
            and _names_session(item.session, words)
        ):
            starts, ends = days.get(item.session, (item.starts, item.ends))
            days[item.session] = min(starts, item.starts), max(ends, item.ends)
    return [
        ComingExamSession(
            session=name, starts=starts, ends=ends, note=_UNPUBLISHED_NOTE
        )
        for name, (starts, ends) in days.items()
    ]


def _coming_sessions(
    schedule: list[dict],
    exams: list[Exam],
    asked: list[str],
    days: tuple[date | None, date | None],
    today: str,
) -> list[ComingExamSession]:
    """What the coming sessions say about a course, for the asked session and days."""
    latest = _latest_dates(schedule)
    known = {*latest, *(item.session for item in coming_unpublished(today))}
    words = _known_words(known, asked)
    kinds = _recent_kinds(exams, latest, today)
    semester = _midterm_semester(kinds)
    date_from, date_to = days
    # Other days than a schedule's say nothing about it.
    in_days = [
        name
        for name, last in latest.items()
        if _names_session(name, words)
        # A summer course is not missing from the winter midterms: a row with
        # their days would be taken for its own.
        and (semester is None or "Колоквиум" not in name or f" {semester} - " in name)
        and (date_from is None or date_from.isoformat() <= last)
        and (date_to is None or date_to.isoformat() >= today)
    ]
    rows = [
        *_absent(schedule, exams, in_days, today),
        *_unpublished(kinds, latest, words, today),
    ]
    return sorted(rows, key=lambda row: row.starts)


def _similar(
    schedule: list[dict],
    names: tuple[str, str],
    words: list[str],
    days: tuple[date | None, date | None],
    today: str,
) -> list[SimilarExam] | None:
    """The coming exams of similarly named courses, for the asked session and days."""
    date_from, date_to = days
    coming = [
        _exam(row)
        for row in schedule
        if (row.get("date") or "") >= today
        and _names_session(row["session"]["name"], words)
    ]
    asked_days = [
        exam
        for exam in coming
        if (date_from is None or (exam.date or "") >= date_from.isoformat())
        and (date_to is None or (exam.date or "") <= date_to.isoformat())
    ]
    outside = _session_exams_outside(coming, date_from, date_to)
    return similar_exams([*asked_days, *outside], *names, former_course_names())


def list_exams(
    *,
    course: str | None = None,
    session: str | None = None,
    program: StudyProgram | None = None,
    study_year: int | None = None,
    accreditation: AccreditationYear = AccreditationYear.Y2023,
    upcoming: bool = False,
    changes: bool = False,
    date_from: date | None = None,
    date_to: date | None = None,
    today: date | None = None,
    limit: int = DEFAULT_EXAM_LIMIT,
    offset: int = 0,
) -> ExamPage:
    if date_from is not None and date_to is not None and date_from > date_to:
        return ExamPage(total=0, truncated=False, error="`date_from` е по `date_to`")
    if study_year is not None and program is None:
        return ExamPage(
            total=0,
            truncated=False,
            error="`study_year` бара и `program`: прашај за студиската програма",
        )
    scope: str | None = None
    statuses: dict[str, str] | None = None
    if program is not None:
        scope = f"{program.value}, акредитација {accreditation.value}"
        if study_year is not None:
            scope += f", {study_year}. година"
        statuses = program_course_statuses(program, study_year, accreditation)
        if not statuses:
            return ExamPage(total=0, truncated=False, error=f"Нема предмети за {scope}")
    this_day = (today or datetime.now(_SKOPJE).date()).isoformat()
    matched: str | None = None
    asked_name = ""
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
        asked_name = found.former_name or found.record["name"]
        course_id = found.record["id"]

    # The whole collection (cached), so that the sessions are ordered by all
    # of their exams and not only by those of one course.
    rows = get_directus_items(
        "exams",
        {"fields": _FIELDS, "limit": -1, "sort": "id"},
        ttl=EXAMS_CACHE_TTL,
    )
    # A name Directus ignores is a booking of a room, such as a training.
    rows = [row for row in rows if row.get("course_match") != "ignored"]
    schedule = rows
    latest = _latest_dates(rows)
    wanted_session = _session_words(session) if session else []
    if changes:
        changed = paginate(
            _changes(
                latest,
                course_id,
                _known_words(set(latest), wanted_session),
                this_day,
                statuses,
            ),
            limit=limit,
            offset=offset,
        )
        return ExamPage(
            total=changed.total,
            truncated=changed.truncated,
            note=changed.note or (None if changed.total else _NO_CHANGES_NOTE),
            changes=changed.items or None,
            course=matched,
            program=scope,
        )
    if course_id is not None:
        rows = [row for row in rows if _links(row, course_id)]

    exams = (
        [_exam(row) for row in rows]
        if statuses is None
        else _of_program(rows, statuses)
    )
    scoped = course_id is not None or program is not None
    # Without a time, an exam may have been moved to another day.
    held = [e.date for e in exams if e.date and e.starts and e.date < this_day]
    coming = (
        _coming_sessions(
            schedule, exams, wanted_session, (date_from, date_to), this_day
        )
        if course_id is not None
        else _program_coming(
            exams, latest, wanted_session, (date_from, date_to), this_day
        )
        if program is not None
        else []
    )
    kinds = _recent_kinds(exams, latest, this_day) if course_id is not None else set()
    semester = _midterm_semester(kinds)
    missing: str | None = None
    held_in: list[str] | None = None
    if wanted_session:
        sessions = {exam.session for exam in exams}
        exams = [exam for exam in exams if _names_session(exam.session, wanted_session)]
        if not exams:
            of_course = f" по „{matched}“" if matched else ""
            if scope:
                of_course += f" за {scope}"
            missing = f"Нема испити{of_course} во сесија „{session}“"
            held_in = sorted(
                sessions, key=lambda name: (latest[name], name), reverse=True
            )[:_SUGGESTED_SESSIONS]
    by_date = upcoming or date_from is not None or date_to is not None
    first_day = date_from
    if upcoming:
        first_day = max(date_from or date.min, date.fromisoformat(this_day))
    arranged = (
        _arranged(schedule, exams, (first_day, date_to)) if scoped and by_date else []
    )
    if upcoming:
        exams = [
            exam for exam in exams if exam.date is not None and exam.date >= this_day
        ]
    outside = _session_exams_outside(exams, date_from, date_to) if scoped else []
    if date_from is not None:
        exams = [e for e in exams if e.date and e.date >= date_from.isoformat()]
    if date_to is not None:
        exams = [e for e in exams if e.date and e.date <= date_to.isoformat()]
    exams += outside + arranged
    session_note = (
        f"Испити „во {outside[0].session.split()[-1].lower()}“ значи целата сесија "
        f"„{outside[0].session}“, која трае и надвор од месецот. Наведи ги и "
        f"испитите на: {', '.join(sorted({exam.date or '' for exam in outside}))}."
        if outside
        else None
    )
    if (
        not upcoming
        and matched is None
        and not wanted_session
        and date_from is None
        and date_to is None
        and exams
    ):
        # Without a course, a session or dates, the newest session's schedule.
        newest = max(
            {exam.session for exam in exams}, key=lambda name: (latest[name], name)
        )
        exams = [exam for exam in exams if exam.session == newest]

    older_note: str | None = None
    if course_id is not None and not wanted_session and not by_date:
        exams, older_note = _recent_years(exams, this_day)

    # Upcoming exams and those of given days by date, across sessions.
    ordered = (
        sorted(
            exams,
            key=lambda exam: (
                exam.date or latest.get(exam.session, ""),
                exam.starts or _NO_TIME,
                exam.title,
            ),
        )
        if by_date
        else _ordered(exams, latest)
    )
    if program is not None:
        # In a long list by date the model mixed the two up and left some out.
        sessions_in_order = list(dict.fromkeys(exam.session for exam in ordered))
        ordered.sort(
            key=lambda exam: (
                sessions_in_order.index(exam.session),
                not _is_mandatory(exam.program_status or ""),
            )
        )
    similar = (
        _similar(
            schedule,
            (asked_name, matched),
            _known_words(set(latest), wanted_session),
            (date_from, date_to),
            this_day,
        )
        if matched is not None
        else None
    )
    if similar and not kinds:
        # An old course no longer has exams: that it is missing from the schedule
        # was read as doubt about the exams of the courses meant. A note that
        # names unmatched exams stays.
        coming = [row for row in coming if row.note != _ABSENT_NOTE]
    held_note = (
        _held_note(exams, held, this_day)
        if course_id is not None and not upcoming
        else None
    )
    midterms_note = (
        _midterms_apart(schedule, exams, wanted_session, this_day)
        if wanted_session and course_id is None
        else None
    )
    unmatched_note = _unmatched_note(schedule, exams) if program is not None else None
    page = paginate(ordered, limit=limit, offset=offset)
    return ExamPage(
        total=page.total,
        truncated=page.truncated,
        note=" ".join(
            note
            for note in (
                midterms_note,
                session_note,
                held_note,
                older_note,
                unmatched_note,
                page.note,
            )
            if note
        )
        or None,
        items=page.items,
        midterms=_MIDTERMS[semester] if semester else None,
        coming=coming or None,
        similar=similar,
        changes=(
            [
                change
                for change in _changes(latest, course_id, [], this_day)
                if _names_session(change.session, wanted_session)
            ]
            if course_id is not None
            else None
        )
        or None,
        course=matched,
        program=scope,
        error=missing,
        suggestions=held_in,
    )
