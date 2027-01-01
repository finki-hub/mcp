import logging
from typing import Final

from app.schemas.course_details import (
    AccreditationLiterature,
    AccreditationTeachers,
    CourseAllocation,
    CourseBook,
    CourseCurriculum,
    CourseDetails,
    CourseDiscordChannel,
    CourseInclude,
    CourseInProgram,
    CourseRecordingGroup,
    CourseRecordings,
    CourseSyllabusText,
    CourseTeacher,
    ElectiveOffering,
)
from app.tools.directus_lookup import (
    course_labels_by_name,
    find_course,
    former_course_names,
)
from app.tools.prerequisites import (
    courses_unlocked_by,
    name_index,
    name_key,
    named_courses,
)
from app.tools.query_data import query_data
from app.tools.schedule import (
    coming_class_days,
    course_ids,
    current_timetable,
    last_dates,
    sorted_entries,
    timetable_slots,
)
from app.tools.teaching_history import COURSE_NOTE, course_history
from app.utils.availability import is_open, skopje_today, study_window
from app.utils.http_client import get_directus_items, get_recordings

# A course from Directus, with what the caller includes: its place in each
# accreditation, syllabus, equivalent courses, enrollments, and its staff
# and classes in the latest main timetable.

logger = logging.getLogger(__name__)

_NOT_OFFERED = "нема"
_DISCORD_CHANNEL_URL = "https://discord.com/channels/810997107376914444/{}"

_BASE_FIELDS = (
    "id",
    "name",
    "name_en",
    "abbreviation",
    "status",
    "tags",
    "degree_cycle",
)
_INCLUDED_FIELDS: dict[CourseInclude, tuple[str, ...]] = {
    CourseInclude.CURRICULA: (
        "curricula.credits",
        "curricula.generation.code",
        "curricula.generation.published",
        "curricula.entry.name",
        "curricula.entry.code",
        "curricula.entry.semester",
        "curricula.entry.prerequisites",
        "curricula.entry.program_states.state",
        "curricula.entry.program_states.program.name",
    ),
    CourseInclude.SYLLABUS: ("objectives", "content", "objectives_en", "content_en"),
    CourseInclude.EQUIVALENCIES: (
        "equivalencies.members.label",
        "equivalencies.members.generation.code",
    ),
    CourseInclude.ENROLLMENTS: (
        "enrollments.count",
        "enrollments.academic_year.label",
    ),
    # The names the accreditations give the course, which prerequisites use.
    CourseInclude.UNLOCKS: ("curricula.entry.name",),
    CourseInclude.PROGRAMS: (
        "degree_programs.program.code",
        "degree_programs.kind",
        "degree_programs.semester",
        "degree_programs.group",
        "degree_programs.code",
    ),
    CourseInclude.ACCREDITATION_TEACHERS: (
        "accreditation_staff.sort",
        "accreditation_staff.staff.name",
        "accreditation_staff.generation.code",
        "accreditation_staff.generation.published",
    ),
    CourseInclude.LITERATURE: (
        "curricula.generation.code",
        "curricula.generation.published",
        "curricula.entry.literature",
    ),
    CourseInclude.DISCORD: (
        "discord_channels.discord_channel.channel",
        "discord_channels.discord_channel.chat_channel_id",
        "discord_channels.discord_channel.materials_channel_id",
    ),
}


# Whether the course can still be enrolled and passed in an accreditation,
# from its code (the accreditation year) and the entry's semester.
def _availability(code: object, semester: object) -> dict[str, object]:
    if not (isinstance(semester, int) and str(code).isdigit()):
        return {}
    window = study_window(int(str(code)), semester)
    return {
        "available": is_open(window),
        "available_from": window.available_from,
        "available_until": window.available_until,
    }


def _prerequisite_courses(text: str | None, labels: dict[str, str]) -> list[str] | None:
    """The courses a prerequisite names, with the abbreviations students use.

    From the full names alone, "is АПС a prerequisite" was answered with no.
    """
    if not text:
        return None
    found = named_courses(text, name_index(labels))
    return sorted({labels[n] for n in labels if name_key(n) in found}) or None


def _curricula(record: dict) -> list[CourseCurriculum]:
    labels = course_labels_by_name()
    rows: list[CourseCurriculum] = []
    for link in record.get("curricula") or []:
        generation = link.get("generation") or {}
        if not generation.get("published"):
            continue
        entry = link.get("entry") or {}
        programs = {
            state["program"]["name"]: state["state"]
            for state in entry.get("program_states") or []
            if isinstance(state.get("program"), dict)
            and state.get("state") != _NOT_OFFERED
        }
        name = entry.get("name")
        rows.append(
            CourseCurriculum(
                accreditation=generation["code"],
                code=entry.get("code"),
                name=name if name and name != record["name"] else None,
                semester=entry.get("semester"),
                credits=link.get("credits"),
                **_availability(generation["code"], entry.get("semester")),
                prerequisites=entry.get("prerequisites") or None,
                prerequisite_courses=_prerequisite_courses(
                    entry.get("prerequisites"), labels
                ),
                programs=programs or None,
            ),
        )
    return sorted(rows, key=lambda row: row.accreditation, reverse=True)


def _syllabus(record: dict) -> CourseSyllabusText | None:
    syllabus = CourseSyllabusText(
        objectives=record.get("objectives") or None,
        content=record.get("content") or None,
        objectives_en=record.get("objectives_en") or None,
        content_en=record.get("content_en") or None,
    )
    return syllabus if syllabus.model_dump() else None


def _equivalencies(record: dict) -> list[list[str]] | None:
    groups = [
        sorted(
            f"{member['label']} ({member['generation']['code']})"
            for member in group.get("members") or []
            if member.get("label") and isinstance(member.get("generation"), dict)
        )
        for group in record.get("equivalencies") or []
    ]
    return [group for group in groups if len(group) > 1] or None


def _enrollments(record: dict) -> dict[str, int] | None:
    counts = {
        row["academic_year"]["label"]: row["count"]
        for row in record.get("enrollments") or []
        if isinstance(row.get("academic_year"), dict) and row.get("count")
    }
    return dict(sorted(counts.items(), reverse=True)) or None


# An academic year starts in October.
_FIRST_MONTH = 10


def _enrollments_note(enrollments: dict[str, int], today: str) -> str:
    """Which year is the current one: a summer course has no students in it until
    the spring, and its newest year would be taken for the current one."""
    first_year = int(today[:4]) - (int(today[5:7]) < _FIRST_MONTH)
    current = f"{first_year}/{first_year + 1}"
    last = f"{first_year - 1}/{first_year}"
    return (
        f"Тековната академска година е {current}: "
        f"{enrollments.get(current) or 'сè уште нема податоци'}. "
        f"Минатата е {last}: {enrollments.get(last) or 'нема податоци'}."
    )


def _programs(record: dict) -> list[CourseInProgram] | None:
    rows = [
        CourseInProgram(
            program=row["program"]["code"],
            kind=row["kind"],
            semester=row.get("semester"),
            group=row.get("group"),
            code=row.get("code"),
        )
        for row in record.get("degree_programs") or []
        if isinstance(row.get("program"), dict)
    ]
    # Mandatory first, then by program.
    return (
        sorted(
            rows,
            key=lambda row: (row.kind != "mandatory", row.program, row.semester or 0),
        )
        or None
    )


def _accreditation_teachers(record: dict) -> list[AccreditationTeachers] | None:
    # The teachers each published accreditation names, in its order.
    rows: dict[str, list[tuple[int, str]]] = {}
    for link in record.get("accreditation_staff") or []:
        generation = link.get("generation")
        staff = link.get("staff")
        if not (
            isinstance(generation, dict)
            and generation.get("published")
            and isinstance(staff, dict)
        ):
            continue
        rows.setdefault(generation["code"], []).append(
            (link.get("sort") or 0, staff["name"]),
        )
    return [
        AccreditationTeachers(
            accreditation=code,
            staff=list(dict.fromkeys(name for _sort, name in sorted(names))),
        )
        for code, names in sorted(rows.items(), reverse=True)
    ] or None


def _literature(record: dict) -> list[AccreditationLiterature] | None:
    # An accreditation can hold several entries of a course with the same books.
    books: dict[str, list[CourseBook]] = {}
    for link in record.get("curricula") or []:
        generation = link.get("generation") or {}
        if not generation.get("published"):
            continue
        listed = books.setdefault(generation["code"], [])
        for item in (link.get("entry") or {}).get("literature") or []:
            book = CourseBook.model_validate(item)
            if book not in listed:
                listed.append(book)
    return [
        AccreditationLiterature(accreditation=code, books=listed)
        for code, listed in sorted(books.items(), reverse=True)
        if listed
    ] or None


def _channel_url(channel_id: str | None) -> str | None:
    return _DISCORD_CHANNEL_URL.format(channel_id) if channel_id else None


def _discord(record: dict) -> list[CourseDiscordChannel] | None:
    return [
        CourseDiscordChannel(
            role=channel["channel"],
            chat=_channel_url(channel.get("chat_channel_id")),
            materials=_channel_url(channel.get("materials_channel_id")),
        )
        for link in record.get("discord_channels") or []
        if isinstance(channel := link.get("discord_channel"), dict)
    ] or None


def _name_key(name: object) -> str:
    return " ".join(str(name).split()).casefold()


def _recording_page(course: str) -> CourseRecordings:
    # The recordings site names its pages after the course, sometimes by an
    # older name, so any of the course's names matches.
    wanted = {_name_key(n) for n in [course, *former_course_names().get(course, [])]}
    page = next((p for p in get_recordings() if _name_key(p["course"]) in wanted), None)
    if page is None:
        return CourseRecordings(available=False)
    return CourseRecordings(
        available=True,
        url=page["url"],
        groups=[
            CourseRecordingGroup(
                section=section["section"],
                label=group.get("label"),
                recordings=group["recordings"],
                first=group.get("from"),
                last=group.get("to"),
            )
            for section in page.get("sections") or []
            for group in section.get("groups") or []
        ]
        or None,
        extras=page.get("extras") or None,
    )


def _recordings(course: str) -> CourseRecordings:
    """The course's page on the recordings site; an error when it can't be read."""
    try:
        return _recording_page(course)
    except Exception:
        logger.exception("Could not read the recordings of %s", course)
        return CourseRecordings(available=False, error="Снимките не се достапни")


def _teaching(course_id: int) -> tuple[str | None, list[CourseTeacher]]:
    # The latest main timetable the course is taught in: a summer course
    # keeps its summer staff through the winter.
    rows = get_directus_items(
        "course_teaching",
        {
            "fields": "role,periods,staff.name,timetable.id,timetable.title,timetable.date_from",
            "filter[course][_eq]": course_id,
            "limit": -1,
        },
    )
    timetables = [
        row["timetable"] for row in rows if isinstance(row.get("timetable"), dict)
    ]
    if not timetables:
        return None, []
    latest = max(timetables, key=lambda timetable: timetable.get("date_from") or "")
    rows = [
        row
        for row in rows
        if isinstance(row.get("timetable"), dict)
        and row["timetable"]["id"] == latest["id"]
    ]
    teachers = [
        CourseTeacher(
            staff=row["staff"]["name"], role=row["role"], periods=row["periods"]
        )
        for row in rows
        if isinstance(row.get("staff"), dict)
    ]
    # Professors first, then by name.
    return latest["title"], sorted(
        teachers,
        key=lambda row: (row.role != "professor", row.staff),
    )


# Without it the model tries to work the programmes and semesters out in SQL.
_UNLOCKS_NOTE = (
    "Списокот е за сите програми и семестри. За одредена програма или семестар "
    "повикај `list_courses` со `prerequisite`: „{name}“ и `program`, `semester` "
    "или двете."
)


def _unlocks(record: dict) -> list:
    # The course's own name and the names of its accreditation subjects.
    names = [record["name"]] + [
        link["entry"]["name"]
        for link in record.get("curricula") or []
        if isinstance(link.get("entry"), dict) and link["entry"].get("name")
    ]
    return courses_unlocked_by(names)


def _add_record_parts(
    details: CourseDetails, record: dict, wanted: set[CourseInclude]
) -> None:
    """The included parts read from the course record itself."""
    if CourseInclude.CURRICULA in wanted:
        details.curricula = _curricula(record) or None
    if CourseInclude.SYLLABUS in wanted:
        details.syllabus = _syllabus(record)
    if CourseInclude.EQUIVALENCIES in wanted:
        details.equivalencies = _equivalencies(record)
    if CourseInclude.ENROLLMENTS in wanted:
        details.enrollments = _enrollments(record)
        if details.enrollments:
            details.enrollments_note = _enrollments_note(
                details.enrollments, skopje_today()
            )
    if CourseInclude.PROGRAMS in wanted:
        details.programs = _programs(record)
    if CourseInclude.UNLOCKS in wanted:
        details.unlocks = _unlocks(record) or None
        if details.unlocks:
            details.unlocks_note = _UNLOCKS_NOTE.format(name=record["name"])
    if CourseInclude.DISCORD in wanted:
        details.discord = _discord(record)
    if CourseInclude.LITERATURE in wanted:
        details.literature = _literature(record)
    if CourseInclude.ACCREDITATION_TEACHERS in wanted:
        details.accreditation_teachers = _accreditation_teachers(record)


def _add_timetable_parts(
    details: CourseDetails, course_id: int, wanted: set[CourseInclude]
) -> None:
    """The included parts read from the timetables."""
    if CourseInclude.TEACHING in wanted:
        details.teaching_timetable, teachers = _teaching(course_id)
        details.teaching = teachers or None
    if CourseInclude.TEACHING_HISTORY in wanted:
        details.teaching_history = course_history(course_id)
        if any(year.probable_teachers for year in details.teaching_history or []):
            details.teaching_history_note = COURSE_NOTE
    if CourseInclude.SCHEDULE in wanted:
        timetable = current_timetable()
        if timetable is not None:
            details.timetable = timetable["title"]
            details.schedule = sorted_entries(
                [
                    slot
                    for slot in timetable_slots(timetable["id"])
                    if course_id in course_ids(slot)
                ],
            )
            # The timetable's title can end after the classes do.
            if details.schedule and (days := coming_class_days(timetable)):
                details.classes_until = days.last
                details.last_dates = last_dates(days)
                details.days_without_classes = days.without or None


def _offering(course_id: int, ask_url: str) -> list[ElectiveOffering]:
    """Whether an elective was held the last time each of its semesters came round."""
    result = query_data(
        "select distinct accreditation, semester, in_timetable, timetable_year, "  # noqa: S608
        "students, students_year, recently_held, last_classes from elective_courses "
        f"where course_id = {int(course_id)} and semester is not null "
        "order by accreditation desc, semester",
        ask_url,
    )
    if result.error:
        logger.warning("offering of course %s not read: %s", course_id, result.error)
    offerings = []
    for row in result.rows or []:
        entry = dict(zip(result.columns or [], row, strict=True))
        students, year = entry["students"], entry["students_year"]
        timetable_year = entry["timetable_year"]
        # A timetable newer than the enrolments decides alone.
        newer = timetable_year != year
        classes = "има часови" if entry["in_timetable"] else "нема часови"
        offerings.append(
            ElectiveOffering(
                accreditation=str(entry["accreditation"]),
                semester=int(str(entry["semester"])),
                held=bool(entry["in_timetable"] if newer else entry["recently_held"]),
                note=(
                    f"Во распоредот за {timetable_year} {classes}; запишани студенти "
                    f"во {year}: {students}"
                ),
                last_classes=str(entry["last_classes"])
                if entry["last_classes"]
                else None,
            )
        )
    return offerings


_ALLOCATION_PARTS: Final = frozenset(
    {
        CourseInclude.TEACHING,
        CourseInclude.SCHEDULE,
        CourseInclude.ENROLLMENTS,
        CourseInclude.CURRICULA,
    }
)
_LAST_WINTER_MONTH: Final = 1


def _current_semester(today: str) -> tuple[str, int]:
    """The semester as the allocation orders it: ('2026-27', 0), 1 for summer."""
    year, month = int(today[:4]), int(today[5:7])
    first_year = year - (month < _FIRST_MONTH)
    summer = _LAST_WINTER_MONTH < month < _FIRST_MONTH
    return f"{first_year}-{(first_year + 1) % 100:02}", int(summer)


def _semester_label(semester: tuple[str, int]) -> str:
    first_year = int(semester[0][:4])
    return f"{first_year}/{first_year + 1} {'летен' if semester[1] else 'зимски'}"


def _allocation_note(allocations: list[CourseAllocation], current: str) -> str:
    parts = [
        f"Тековен семестар: {current}.",
        (
            "Само `first_time_students` брои студенти што прв пат го запишале "
            "предметот; `enrollments` ги брои сите."
        ),
    ]
    if any(row.semester == current and row.teachers for row in allocations):
        parts.append(
            "Предметот има назначени наставници за тековниот семестар: ако нема "
            "часови во распоредот, кажи кој е назначен и дека нема часови во "
            "распоредот, а не дека не се држи или нема наставник."
        )
    # The labels sort by time: 'зимски' comes before 'летен'.
    if all(row.semester < current for row in allocations):
        parts.append(
            "Распределбата е од поранешен семестар: кажи од кој, и не кажувај дека "
            "тие наставници го предаваат сега."
        )
    if all(row.semester > current for row in allocations):
        parts.append(
            "Распределбата е за иден семестар: кажи за кој, и не кажувај дека тие "
            "наставници го предаваат сега."
        )
    if any(" / " in row.subject for row in allocations):
        parts.append(
            "Ставка со „ / “ во `subject` е за повеќе предмети заедно: кога даваш "
            "нејзин број или наставници, кажи за кои предмети се."
        )
    return " ".join(parts)


def _allocation(
    course_id: int, ask_url: str, current: tuple[str, int]
) -> list[CourseAllocation]:
    """The faculty's allocation of the course in this and the coming semesters, or
    in the newest one before them. A semester can list a course more than once."""
    result = query_data(
        "select a.semester, a.subject, a.first_time, "  # noqa: S608
        # Teachers not named yet are 'Демонстратор 1', 'Индустрија 2'.
        "json_agg(distinct s.name) filter (where s.staff is not null "
        "or s.name !~ '^(Демонстратор|Индустрија) [0-9]+$'), "
        "bool_or(s.mentoring) "
        "from teaching_allocations a "
        "join teaching_allocation_courses c on c.allocation = a.id "
        "left join teaching_allocation_staff s on s.allocation = a.id "
        f"where c.course = {int(course_id)} "
        "group by a.id, a.semester, a.subject, a.first_time "
        # '2026-27-S' comes after '2026-27-W'.
        "order by left(a.semester, 7) desc, right(a.semester, 1), a.subject",
        ask_url,
    )
    if result.error:
        logger.warning("allocation of course %s not read: %s", course_id, result.error)
    allocations: list[tuple[tuple[str, int], CourseAllocation]] = []
    for semester_code, subject, first_time, teachers, mentoring in result.rows or []:
        code = str(semester_code)
        semester = (code[:7], int(code.endswith("S")))
        allocations.append(
            (
                semester,
                CourseAllocation(
                    semester=_semester_label(semester),
                    subject=str(subject),
                    teachers=[str(name) for name in teachers]
                    if isinstance(teachers, list)
                    else None,
                    first_time_students=None
                    if first_time is None
                    else int(str(first_time)),
                    mentoring=True if mentoring else None,
                ),
            )
        )
    if not allocations:
        return []
    oldest = min(current, allocations[0][0])
    return [allocation for semester, allocation in allocations if semester >= oldest]


def get_course(
    name: str,
    include: list[CourseInclude] | None = None,
    ask_url: str = "",
) -> CourseDetails:
    found = find_course(name)
    if found.record is None:
        return CourseDetails(
            name=name, error=found.error, suggestions=found.suggestions
        )

    wanted = set(include or ())
    fields: list[str] = list(_BASE_FIELDS)
    for part in wanted:
        fields.extend(_INCLUDED_FIELDS.get(part, ()))
    records = get_directus_items(
        "courses",
        {"fields": ",".join(sorted(fields)), "filter[id][_eq]": found.record["id"]},
    )
    if not records:
        return CourseDetails(name=name, error=f"„{name}“ не е пронајден (предмети)")
    record = records[0]

    details = CourseDetails(
        name=record["name"],
        name_en=record.get("name_en") or None,
        abbreviation=record.get("abbreviation") or None,
        former_name=found.former_name,
        status=record.get("status") or None,
        tags=record.get("tags") or None,
        cycle=record.get("degree_cycle") or None,
    )
    _add_record_parts(details, record, wanted)
    _add_timetable_parts(details, record["id"], wanted)
    if ask_url and CourseInclude.CURRICULA in wanted:
        details.offering = _offering(record["id"], ask_url) or None
    if ask_url and wanted & _ALLOCATION_PARTS:
        current = _current_semester(skopje_today())
        details.allocation = _allocation(record["id"], ask_url, current) or None
        if details.allocation:
            details.allocation_note = _allocation_note(
                details.allocation, _semester_label(current)
            )
    if CourseInclude.RECORDINGS in wanted:
        details.recordings = _recordings(record["name"])
    return details
