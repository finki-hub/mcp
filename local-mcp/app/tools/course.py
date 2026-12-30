import math
import re
from typing import NamedTuple

from app.schemas.course import (
    Accreditation,
    AccreditationMatch,
    AccreditationYear,
    CourseData,
    CourseList,
    CourseMatch,
    CourseStatus,
    CourseTag,
    SemesterType,
    Staff,
    StudyProgram,
)
from app.tools.directus_lookup import former_course_names
from app.tools.prerequisites import name_index, name_key, named_courses
from app.utils.abbreviation_matcher import (
    build_abbreviation_index,
    names_by_initials,
    resolve_abbreviation,
)
from app.utils.availability import StudyWindow, is_open, study_window
from app.utils.http_client import get_courses
from app.utils.pagination import paginate
from app.utils.query_matcher import (
    match_query_to_group,
    transliterate_and_normalize,
)

DEFAULT_COURSE_LIMIT = 50

_NOT_OFFERED = "нема"
_NO_PREREQUISITE = "нема"
_PARTICIPANTS_YEAR_RE = re.compile(r"^\d{4}/\d{4}$")
_ACCREDITATION_FIELD_RE = re.compile(r"^(\d{4})-(.+)$")


def _to_int(value: object, default: int = 0) -> int:
    try:
        return int(str(value))
    except ValueError, TypeError:
        return default


def _to_credits(value: object) -> int | float:
    # Some courses carry fractional ECTS credits, such as 7.5.
    try:
        credits = float(str(value))
    except ValueError:
        return 0
    if not math.isfinite(credits) or credits < 0:
        return 0
    return int(credits) if credits.is_integer() else credits


def _split_people(value: str | None) -> list[str]:
    if not value:
        return []
    return [line.strip() for line in value.split("\n") if line.strip()]


def _split_tags(value: str | None) -> list[str]:
    tags = (tag.strip() for tag in (value or "").split(","))
    return [CourseTag.from_upstream(tag) or tag for tag in tags if tag]


def _set_accreditation_field(
    accreditation: Accreditation,
    field: str,
    value: object,
) -> None:
    if field == "available":
        accreditation.active = str(value).upper() == "TRUE"
    elif field == "available-from":
        accreditation.available_from = str(value) or None
    elif field == "available-until":
        accreditation.available_until = str(value) or None
    elif field == "credits":
        accreditation.credits = _to_credits(value)
    elif field in {"level", "semester"}:
        setattr(accreditation, field, _to_int(value))
    elif field == "prerequisite":
        setattr(accreditation, field, value or None)
    elif field in {"name", "code"}:
        setattr(accreditation, field, value)


def _build_accreditations(record: dict) -> dict[str, Accreditation]:
    accreditations: dict[str, Accreditation] = {}
    offered: dict[str, dict[str, str]] = {}
    for key, value in record.items():
        field_match = _ACCREDITATION_FIELD_RE.match(key)
        if not field_match:
            continue
        version, field = field_match.group(1), field_match.group(2)
        accreditation = accreditations.setdefault(
            version,
            Accreditation(available=False),
        )

        if field == "channel":
            continue
        if field.startswith("state-"):
            program = StudyProgram.from_upstream(field.removeprefix("state-"))
            if program and value and value != _NOT_OFFERED:
                offered.setdefault(version, {})[program] = value
        else:
            _set_accreditation_field(accreditation, field, value)

    for version, programs in offered.items():
        accreditations[version].offered_in = programs
    for accreditation in accreditations.values():
        _settle_availability(accreditation)
    return accreditations


# courses.json's `<year>-available` says whether the course is open in the
# accreditation on the day the file was built. The course is in the
# accreditation whenever its entry is there; whether it is open is judged
# today from its dates when the file gives them, else by the flag.
def _settle_availability(accreditation: Accreditation) -> None:
    accreditation.available = bool(
        accreditation.active or accreditation.name or accreditation.code
    )
    if not accreditation.available:
        accreditation.active = None
    elif accreditation.available_from and accreditation.available_until:
        accreditation.active = is_open(
            StudyWindow(accreditation.available_from, accreditation.available_until)
        )


def _build_course(record: dict) -> CourseData:
    participants = {
        key: _to_int(value)
        for key, value in record.items()
        if _PARTICIPANTS_YEAR_RE.match(key)
    }

    return CourseData(
        name=record.get("name", ""),
        abbreviation=record.get("abbreviation") or None,
        tags=_split_tags(record.get("tags")),
        channel=str(record.get("channel") or "").upper() == "TRUE",
        staff=Staff(
            professors=_split_people(record.get("professors")),
            assistants=_split_people(record.get("assistants")),
        ),
        participants=participants,
        accreditations=_build_accreditations(record),
    )


def _base_status(value: str) -> str:
    return value.split(" (", maxsplit=1)[0].strip()


# The same program was renamed between accreditations, so a filter on either code
# must match the course's entry under the other.
_SAME_PROGRAM: dict[str, str] = {
    StudyProgram.KE: StudyProgram.IE,
    StudyProgram.IE: StudyProgram.KE,
}


def _evaluate_offering(
    offered: dict[str, str],
    program: StudyProgram | None,
    status: CourseStatus | None,
) -> tuple[dict[str, str] | None, bool]:
    offered_match: dict[str, str] | None = None
    matched = True

    if program is not None:
        key = program if program in offered else _SAME_PROGRAM.get(program, program)
        offered_match = {key: offered[key]} if key in offered else {}
        if key not in offered or (
            status is not None and _base_status(offered[key]) != status
        ):
            matched = False
    elif status is not None:
        offered_match = {p: v for p, v in offered.items() if _base_status(v) == status}
        if not offered_match:
            matched = False

    return offered_match, matched


class _AccreditationFilter(NamedTuple):
    program: StudyProgram | None
    status: CourseStatus | None
    semester: int | None
    semester_type: SemesterType | None
    accreditation: AccreditationYear | None
    credits: float | None = None
    without_prerequisite: bool = False
    # The prerequisite texts that require the course asked about.
    requiring: frozenset[str] | None = None

    @property
    def reports(self) -> bool:
        return (
            self.program is not None
            or self.status is not None
            or self.semester is not None
            or self.semester_type is not None
            or self.credits is not None
            or self.without_prerequisite
            or self.requiring is not None
        )

    @property
    def scopes(self) -> bool:
        return self.reports or self.accreditation is not None


def _programs_summary(offered: dict[str, str]) -> str | None:
    # The status is implied by the filter; keep only qualifiers such as "(4 г.)".
    summary = ", ".join(
        program + value.removeprefix(_base_status(value))
        for program, value in offered.items()
    )
    return summary or None


def _mandatory_programs(offered: dict[str, str]) -> str | None:
    return _programs_summary(
        {
            program: status
            for program, status in offered.items()
            if _base_status(status) == CourseStatus.MANDATORY
        }
    )


# A program that has the course in another semester says so in its status:
# "задолжителен (сем. 1)".
_PROGRAM_SEMESTER_RE = re.compile(r"\(сем\. (\d)\)")


def _program_semester(
    accreditation: Accreditation,
    offered_match: dict[str, str] | None,
) -> int | None:
    for status in (offered_match or {}).values():
        if own := _PROGRAM_SEMESTER_RE.search(status):
            return int(own.group(1))
    return accreditation.semester


def _matches_semester(
    actual: int | None,
    semester: int | None,
    semester_type: SemesterType | None,
) -> bool:
    if semester is not None and actual != semester:
        return False
    if semester_type is None:
        return True
    return actual is not None and (actual % 2 == 1) == (
        semester_type == SemesterType.WINTER
    )


def _matches_prerequisite(
    accreditation: Accreditation,
    filters: _AccreditationFilter,
) -> bool:
    required = accreditation.prerequisite or ""
    if filters.without_prerequisite and required:
        return False
    return filters.requiring is None or required in filters.requiring


def _evaluate_accreditation(
    year: str,
    accreditation: Accreditation,
    filters: _AccreditationFilter,
) -> tuple[AccreditationMatch, bool]:
    offered_match, matched = _evaluate_offering(
        accreditation.offered_in or {},
        filters.program,
        filters.status,
    )
    semester = accreditation.semester
    if filters.program is not None:
        semester = _program_semester(accreditation, offered_match)
    active = accreditation.active
    if semester is not None and semester != accreditation.semester:
        # The course's dates are those of its usual semester.
        active = is_open(study_window(int(year), semester))
    programs = None
    mandatory_in = None
    if filters.program is None and offered_match is not None:
        programs = _programs_summary(offered_match)
        offered_match = None
        if filters.status == CourseStatus.ELECTIVE:
            mandatory_in = _mandatory_programs(accreditation.offered_in or {})
    if filters.credits is not None and accreditation.credits != filters.credits:
        matched = False
    if not _matches_prerequisite(accreditation, filters):
        matched = False
    matched = matched and _matches_semester(
        semester,
        filters.semester,
        filters.semester_type,
    )

    return AccreditationMatch(
        offered_in=offered_match,
        programs=programs,
        mandatory_in=mandatory_in,
        semester=semester if filters.semester is None else None,
        prerequisite=accreditation.prerequisite or _NO_PREREQUISITE,
        active=False if active is False else None,
    ), matched


def program_course_statuses(
    program: StudyProgram,
    study_year: int | None = None,
    accreditation: AccreditationYear = AccreditationYear.Y2023,
) -> dict[str, str]:
    """A program's courses, of one study year if given, with their status in it.

    A course is listed under its current name and that of the accreditation.
    """
    statuses: dict[str, str] = {}
    for course in _course_snapshot().courses:
        entry = course.accreditations.get(accreditation)
        if entry is None:
            continue
        offered, matched = _evaluate_offering(entry.offered_in or {}, program, None)
        if not matched or not offered:
            continue
        semester = _program_semester(entry, offered)
        if study_year is not None and (
            semester is None or (semester + 1) // 2 != study_year
        ):
            continue
        for name in {course.name, entry.name or course.name}:
            statuses[name_key(name)] = next(iter(offered.values()))
    return statuses


def _resolve_staff_groups(names: list[str], pool: list[str]) -> list[list[str]] | None:
    groups: list[list[str]] = []
    for name in names:
        group = match_query_to_group(name, pool)
        if group is None:
            return None
        groups.append(group)
    return groups


class _StaffFilter(NamedTuple):
    groups: list[list[str]] | None
    candidates: set[str]


def _staff_filter(
    names: list[str] | None,
    courses: list[CourseData],
    role: str,
) -> _StaffFilter:
    if not names:
        return _StaffFilter(None, set())
    pool = sorted({n for c in courses for n in getattr(c.staff, role)})
    groups = _resolve_staff_groups(names, pool)
    return _StaffFilter(groups, {m for group in (groups or []) for m in group})


def _matches_staff(people: list[str], staff_filter: _StaffFilter) -> bool:
    return staff_filter.groups is None or all(
        any(person in people for person in group) for group in staff_filter.groups
    )


def _matching_accreditations(
    course: CourseData,
    filters: _AccreditationFilter,
) -> dict[str, AccreditationMatch]:
    entries: dict[str, AccreditationMatch] = {}
    for year, acc in (course.accreditations or {}).items():
        if not acc.available:
            continue
        if filters.accreditation is not None and year != filters.accreditation:
            continue
        entry, matched = _evaluate_accreditation(year, acc, filters)
        if matched:
            entries[year] = entry
    return entries


def _matches_course_filters(
    course: CourseData,
    tags: list[CourseTag] | None,
    professors: _StaffFilter,
    assistants: _StaffFilter,
) -> bool:
    if tags is not None and not all(tag in (course.tags or []) for tag in tags):
        return False
    return _matches_staff(course.staff.professors, professors) and _matches_staff(
        course.staff.assistants,
        assistants,
    )


def _course_match(
    course: CourseData,
    tags: list[CourseTag] | None,
    professors: _StaffFilter,
    assistants: _StaffFilter,
    accreditations: dict[str, AccreditationMatch] | None,
    *,
    participants: int | None = None,
    former_name: str | None = None,
) -> CourseMatch:
    return CourseMatch(
        name=course.name,
        former_name=former_name,
        abbreviation=course.abbreviation,
        tags=course.tags if tags is not None else None,
        professors=[p for p in course.staff.professors if p in professors.candidates]
        or None,
        assistants=[a for a in course.staff.assistants if a in assistants.candidates]
        or None,
        participants=participants,
        accreditations=accreditations,
    )


def _reported_accreditations(
    entries: dict[str, AccreditationMatch],
    report: bool,
) -> dict[str, AccreditationMatch] | None:
    return entries if report else None


class _Snapshot(NamedTuple):
    records: list[dict]
    courses: list[CourseData]
    latest_participants_year: str | None
    # The latest year whose summer semester has started, so all counts are in.
    latest_full_participants_year: str | None


_snapshots: list[_Snapshot] = []


def _semester_parities(course: CourseData) -> set[int]:
    return {
        accreditation.semester % 2
        for accreditation in course.accreditations.values()
        if accreditation.available and accreditation.semester
    }


def _latest_full_year(courses: list[CourseData], years: set[str]) -> str | None:
    # Summer courses hold 0, or a few early enrolments, until their semester starts.
    summer = [course for course in courses if _semester_parities(course) == {0}]
    totals = {
        year: sum(course.participants.get(year, 0) for course in summer)
        for year in years
    }
    enough = max(totals.values(), default=0) / 4
    full = {year for year, total in totals.items() if total >= enough}
    return max(full, default=None)


def _default_participants_year(
    snapshot: _Snapshot,
    semester: int | None,
    semester_type: SemesterType | None,
) -> str | None:
    winter = (
        semester % 2 == 1
        if semester is not None
        else semester_type == SemesterType.WINTER
    )
    return (
        snapshot.latest_participants_year
        if winter
        else snapshot.latest_full_participants_year
    )


def latest_full_participants_year() -> str | None:
    """The latest academic year with students in the summer courses too."""
    return _course_snapshot().latest_full_participants_year


def _course_snapshot() -> _Snapshot:
    # The HTTP cache returns the same list object until it refreshes, so the parsed
    # courses are rebuilt only when upstream data changes.
    records = get_courses()
    if _snapshots and _snapshots[0].records is records:
        return _snapshots[0]

    # courses.json also carries the master's courses (cycle "second"), which
    # have no undergraduate accreditation; get_course covers them.
    courses = [
        _build_course(record) for record in records if record.get("cycle") != "second"
    ]
    years = {
        year
        for course in courses
        for year, count in course.participants.items()
        if count > 0
    }
    latest = max(years, default=None)
    snapshot = _Snapshot(records, courses, latest, _latest_full_year(courses, years))
    _snapshots[:] = [snapshot]
    return snapshot


class _QueryFilter(NamedTuple):
    normalized: str
    abbreviation_matches: list[str]
    former_names: dict[str, list[str]]


def _query_filter(query: str | None, snapshot: _Snapshot) -> _QueryFilter | None:
    query = (query or "").strip()
    if not query:
        return None
    query_filter = _QueryFilter(
        transliterate_and_normalize(query),
        resolve_abbreviation(query, build_abbreviation_index(snapshot.records)),
        former_course_names(),
    )
    if any(_matches_query(course, query_filter) for course in snapshot.courses):
        return query_filter
    # Last, as in find_course: initials can also be part of another name.
    by_initials = names_by_initials(query, [c.name for c in snapshot.courses])
    return query_filter._replace(abbreviation_matches=by_initials)


def _matches_query(course: CourseData, query: _QueryFilter | None) -> bool:
    if query is None:
        return True
    # An exact abbreviation wins over substrings, so "НП" does not also match "БнП".
    if query.abbreviation_matches:
        return course.name in query.abbreviation_matches
    names = [course.name, course.abbreviation or "", *_former_names(course, query)]
    return any(query.normalized in transliterate_and_normalize(n) for n in names)


def _former_names(course: CourseData, query: _QueryFilter) -> list[str]:
    names = [acc.name for acc in course.accreditations.values() if acc.name]
    return names + query.former_names.get(course.name, [])


def _letters(name: str) -> str:
    return "".join(filter(str.isalnum, transliterate_and_normalize(name)))


def _former_name(
    course: CourseData,
    query: _QueryFilter | None,
    current_names: set[str],
) -> str | None:
    """The old name the query found the course by, when its own name does not fit."""
    if query is None or query.abbreviation_matches:
        return None
    if any(
        query.normalized in transliterate_and_normalize(name)
        for name in (course.name, course.abbreviation or "")
    ):
        return None
    old_names = [
        name
        for name in _former_names(course, query)
        if query.normalized in transliterate_and_normalize(name)
        # A name still in use is an equivalent course's, or this one's respelled.
        and _letters(name) not in current_names
    ]
    # The shortest name that contains the query is the closest to it.
    return min(old_names, key=len, default=None)


def _requiring_texts(name: str | None, snapshot: _Snapshot) -> frozenset[str] | None:
    """The prerequisite texts that name a course, under any name it has had."""
    query = _query_filter(name, snapshot)
    if query is None:
        return None
    texts = {
        accreditation.prerequisite
        for course in snapshot.courses
        for accreditation in course.accreditations.values()
        if accreditation.prerequisite
    }
    names = {
        course.name: [course.name, *_former_names(course, query)]
        for course in snapshot.courses
    }
    targets = {
        name_key(each)
        for course, own in names.items()
        if course in query.abbreviation_matches
        or query.normalized in map(transliterate_and_normalize, own)
        for each in own
    }
    if targets:
        known = name_index(each for own in names.values() for each in own)
        return frozenset(text for text in texts if named_courses(text, known) & targets)
    # Not a course's name: a part of one, or a number of credits.
    return frozenset(
        text for text in texts if query.normalized in transliterate_and_normalize(text)
    )


def _required_note(name: str | None, snapshot: _Snapshot) -> str | None:
    """Which courses an abbreviation of a prerequisite stands for.

    The prerequisite texts name courses in full, so a result alone reads as if
    the abbreviation were some other course.
    """
    query = _query_filter(name, snapshot)
    if query is None:
        return None
    # The index has the master's courses too, which are not searched here.
    courses = [
        f"„{course.name}“"
        for course in snapshot.courses
        if course.name in query.abbreviation_matches
        and transliterate_and_normalize(course.name) != query.normalized
    ]
    if not courses:
        return None
    return f"Кратенката „{(name or '').strip()}“ значи: {', '.join(courses)}."


class _ParticipantFilter(NamedTuple):
    year: str | None
    minimum: int | None
    maximum: int | None
    reports: bool


def _participant_count(
    course: CourseData,
    filters: _ParticipantFilter,
) -> tuple[int | None, bool]:
    if not filters.reports:
        return None, True
    count = course.participants.get(filters.year, 0) if filters.year else 0
    if filters.minimum is None and filters.maximum is None:
        return count, True
    # Upstream stores 0 for courses not running that year, so a range filter skips
    # them unless the caller asks for them with min_participants=0.
    if count == 0 and filters.minimum != 0:
        return count, False
    within = (filters.minimum is None or count >= filters.minimum) and (
        filters.maximum is None or count <= filters.maximum
    )
    return count, within


def _course_list(
    matches: list[CourseMatch],
    participants: _ParticipantFilter,
    limit: int,
    offset: int,
    note: str | None = None,
) -> CourseList:
    page = paginate(matches, limit=limit, offset=offset)
    return CourseList(
        total=page.total,
        truncated=page.truncated,
        note=" ".join(each for each in (note, page.note) if each) or None,
        participants_year=participants.year if participants.reports else None,
        items=page.items,
    )


def _accreditations_kept(
    course: CourseData,
    accreditation_filter: _AccreditationFilter,
) -> tuple[bool, dict[str, AccreditationMatch] | None]:
    """Whether a course passes the accreditation filters, and what to report."""
    if not accreditation_filter.scopes:
        return True, None
    matched_entries = _matching_accreditations(course, accreditation_filter)
    if not matched_entries:
        return False, None
    return True, _reported_accreditations(matched_entries, accreditation_filter.reports)


def list_courses(
    *,
    program: StudyProgram | None = None,
    status: CourseStatus | None = None,
    semester: int | None = None,
    semester_type: SemesterType | None = None,
    accreditation: AccreditationYear | None = None,
    credits: float | None = None,
    without_prerequisite: bool = False,
    prerequisite: str | None = None,
    tags: list[CourseTag] | None = None,
    professors: list[str] | None = None,
    assistants: list[str] | None = None,
    query: str | None = None,
    participants_year: str | None = None,
    min_participants: int | None = None,
    max_participants: int | None = None,
    sort_by_participants: bool = False,
    limit: int = DEFAULT_COURSE_LIMIT,
    offset: int = 0,
) -> CourseList:
    snapshot = _course_snapshot()
    courses = snapshot.courses
    participant_filter = _ParticipantFilter(
        participants_year
        or _default_participants_year(snapshot, semester, semester_type),
        min_participants,
        max_participants,
        sort_by_participants
        or any(
            value is not None
            for value in (participants_year, min_participants, max_participants)
        ),
    )

    professor_filter = _staff_filter(professors, courses, "professors")
    assistant_filter = _staff_filter(assistants, courses, "assistants")
    unknown_staff = any(
        names and staff_filter.groups is None
        for names, staff_filter in (
            (professors, professor_filter),
            (assistants, assistant_filter),
        )
    )
    if unknown_staff:
        return _course_list([], participant_filter, limit, offset)

    query_filter = _query_filter(query, snapshot)
    accreditation_filter = _AccreditationFilter(
        program,
        status,
        semester,
        semester_type,
        accreditation,
        credits,
        without_prerequisite,
        _requiring_texts(prerequisite, snapshot),
    )

    current_names = {_letters(course.name) for course in courses}
    matches: list[CourseMatch] = []
    for course in courses:
        if not _matches_query(course, query_filter) or not _matches_course_filters(
            course, tags, professor_filter, assistant_filter
        ):
            continue

        participants, within = _participant_count(course, participant_filter)
        if not within:
            continue

        kept, accreditations = _accreditations_kept(course, accreditation_filter)
        if not kept:
            continue

        matches.append(
            _course_match(
                course,
                tags,
                professor_filter,
                assistant_filter,
                accreditations,
                participants=participants,
                former_name=_former_name(course, query_filter, current_names),
            ),
        )

    if sort_by_participants:
        matches.sort(key=lambda match: -(match.participants or 0))

    return _course_list(
        matches,
        participant_filter,
        limit,
        offset,
        note=_required_note(prerequisite, snapshot),
    )
