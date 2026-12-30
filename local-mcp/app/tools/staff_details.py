from collections import Counter

from app.schemas.staff import StaffProfile
from app.schemas.staff_details import (
    AccreditationCourses,
    CoordinatedProgram,
    MentoredThesis,
    StaffDetails,
    StaffInclude,
    StaffTheses,
    TaughtCourse,
    ThesisRoleCounts,
)
from app.tools.directus_lookup import find_staff
from app.tools.faculty import staff_institute, staff_roles
from app.tools.room import cabinet_place
from app.tools.schedule import (
    coming_class_days,
    current_timetable,
    last_dates,
    sorted_entries,
    staff_ids,
    timetable_slots,
)
from app.tools.teaching_history import STAFF_NOTE, staff_history
from app.utils.consultations_client import get_consultations
from app.utils.http_client import get_directus_items
from app.utils.site_links import timetable_url
from app.utils.theses import is_defended_master

# A staff member from Directus, with what the caller includes: the courses
# and classes of the latest main timetable, their theses and the programs
# they coordinate.

_PROFILE_FIELDS = (
    "id,name,title,position,active,email,cabinet,consultations,courses,profile,"
    "photo,bio,doctoral_mentor"
)
_RECENT_MENTORED = 5
_BY_STAFF = "filter[staff][_eq]"


def _openalex(staff_id: int) -> list[str] | None:
    rows = get_directus_items(
        "staff_openalex_profiles",
        {
            "fields": "openalex_id",
            _BY_STAFF: staff_id,
            "sort": "openalex_id",
            "limit": -1,
        },
    )
    return [f"https://openalex.org/{row['openalex_id']}" for row in rows] or None


def _profile(record: dict) -> StaffProfile:
    return StaffProfile(
        title=record.get("title") or None,
        position=record.get("position") or None,
        active=bool(record.get("active")),
        email=record.get("email") or None,
        cabinet=record.get("cabinet") or None,
        cabinet_place=cabinet_place(record.get("cabinet")),
        consultations=record.get("consultations") or None,
        courses=record.get("courses") or None,
        profile=record.get("profile") or None,
        photo=record.get("photo") or None,
        doctoral_mentor=record.get("doctoral_mentor"),
        openalex=_openalex(record["id"]),
    )


def _teaching(staff_id: int, timetable_id: int) -> list[TaughtCourse]:
    rows = get_directus_items(
        "course_teaching",
        {
            "fields": "role,periods,course.name",
            _BY_STAFF: staff_id,
            "filter[timetable][_eq]": timetable_id,
            "limit": -1,
        },
    )
    courses = [
        TaughtCourse(
            course=row["course"]["name"], role=row["role"], periods=row["periods"]
        )
        for row in rows
        if isinstance(row.get("course"), dict)
    ]
    return sorted(courses, key=lambda course: course.course)


def _thesis_rows(collection: str, staff_id: int, date: str) -> list[dict]:
    return get_directus_items(
        collection,
        {
            "fields": f"role,year,thesis.id,thesis.title,thesis.status,thesis.student_name,thesis.{date}",
            _BY_STAFF: staff_id,
            "limit": -1,
        },
    )


def _counts(rows: list[dict]) -> ThesisRoleCounts:
    roles = Counter(row["role"] for row in rows)
    return ThesisRoleCounts(
        mentor=roles["mentor"],
        member=roles["member"],
        president=roles["president"],
    )


def _mentored(
    kind: str, rows: list[dict], date: str
) -> list[tuple[str, MentoredThesis]]:
    return [
        (
            row["thesis"].get(date) or "",
            MentoredThesis(
                kind=kind,
                title=row["thesis"]["title"],
                student=row["thesis"].get("student_name"),
                status=row["thesis"].get("status"),
                year=row.get("year"),
            ),
        )
        for row in rows
        if row["role"] == "mentor" and isinstance(row.get("thesis"), dict)
    ]


def _dissertations(staff_id: int) -> list[dict]:
    # A dissertation names only its mentor; shaped like a committee row.
    rows = get_directus_items(
        "doctoral_dissertations",
        {
            "fields": "title,student_name,year,presented",
            "filter[mentor][_eq]": staff_id,
            "limit": -1,
        },
    )
    return [{"role": "mentor", "year": row.get("year"), "thesis": row} for row in rows]


def _theses(staff_id: int) -> StaffTheses:
    bachelor = _thesis_rows("bachelor_thesis_staff", staff_id, "submitted")
    master = _thesis_rows("master_thesis_staff", staff_id, "presented")
    doctoral = _dissertations(staff_id)
    mentored = sorted(
        _mentored("bachelor", bachelor, "submitted")
        + _mentored("master", master, "presented")
        + _mentored("doctoral", doctoral, "presented"),
        key=lambda pair: pair[0],
        reverse=True,
    )
    return StaffTheses(
        # As in `stats`: a proposed thesis is not yet one they mentored.
        bachelor=_counts(
            [
                row
                for row in bachelor
                if (row.get("thesis") or {}).get("status") == "Одбрана"
            ]
        ),
        master=_counts(
            [row for row in master if is_defended_master(row.get("thesis") or {})]
        ),
        doctoral=len(doctoral),
        recent_mentored=[thesis for _date, thesis in mentored[:_RECENT_MENTORED]]
        or None,
    )


def _programs(staff_id: int) -> list[CoordinatedProgram]:
    rows = get_directus_items(
        "degree_programs",
        {
            "fields": "code,name",
            "filter[coordinator][_eq]": staff_id,
            "sort": "code",
            "limit": -1,
        },
    )
    return [CoordinatedProgram(code=row["code"], name=row["name"]) for row in rows]


def _accreditation_courses(staff_id: int) -> list[AccreditationCourses] | None:
    # The courses each published accreditation names them a teacher of.
    rows = get_directus_items(
        "course_accreditation_staff",
        {
            "fields": "course.name,generation.code",
            _BY_STAFF: staff_id,
            "filter[generation][published][_eq]": "true",
            "limit": -1,
        },
    )
    courses: dict[str, set[str]] = {}
    for row in rows:
        if isinstance(row.get("course"), dict) and isinstance(
            row.get("generation"), dict
        ):
            courses.setdefault(row["generation"]["code"], set()).add(
                row["course"]["name"],
            )
    return [
        AccreditationCourses(accreditation=code, courses=sorted(names))
        for code, names in sorted(courses.items(), reverse=True)
    ] or None


def _add_timetable_parts(
    details: StaffDetails, staff_id: int, wanted: set[StaffInclude]
) -> None:
    """The included parts read from the latest main timetable."""
    if not wanted & {StaffInclude.TEACHING, StaffInclude.SCHEDULE}:
        return
    timetable = current_timetable()
    if timetable is None:
        return
    details.timetable = timetable["title"]
    if StaffInclude.TEACHING in wanted:
        details.teaching = _teaching(staff_id, timetable["id"])
    if StaffInclude.SCHEDULE in wanted:
        if days := coming_class_days(timetable):
            details.classes_until = days.last
            details.last_dates = last_dates(days)
            details.days_without_classes = days.without or None
        details.schedule = sorted_entries(
            [
                slot
                for slot in timetable_slots(timetable["id"])
                if staff_id in staff_ids(slot)
            ],
        )


def get_staff(
    name: str,
    include: list[StaffInclude] | None = None,
) -> StaffDetails:
    found = find_staff(name)
    if found.record is None:
        return StaffDetails(name=name, error=found.error, suggestions=found.suggestions)

    staff_id = found.record["id"]
    records = get_directus_items(
        "staff",
        {"fields": _PROFILE_FIELDS, "filter[id][_eq]": staff_id},
    )
    if not records:
        # The cached list named someone Directus no longer has.
        return StaffDetails(name=name, error=f"„{name}“ не е пронајден (вработени)")
    record = records[0]
    wanted = set(include or ())
    details = StaffDetails(
        name=record["name"],
        staff=_profile(record),
        institute=staff_institute(staff_id),
        roles=staff_roles(staff_id) or None,
        timetable_url=timetable_url("teacher", record["name"]),
        bio=(record.get("bio") or None) if StaffInclude.BIO in wanted else None,
    )

    _add_timetable_parts(details, staff_id, wanted)
    if StaffInclude.THESES in wanted:
        details.theses = _theses(staff_id)
    if StaffInclude.PROGRAMS in wanted:
        details.programs = _programs(staff_id)
    if StaffInclude.CONSULTATIONS in wanted:
        details.consultations = get_consultations(record.get("consultations"))
    if StaffInclude.ACCREDITATION_COURSES in wanted:
        details.accreditation_courses = _accreditation_courses(staff_id)
    if StaffInclude.TEACHING_HISTORY in wanted:
        details.teaching_history = staff_history(staff_id)
        if any(course.probable_years for course in details.teaching_history or []):
            details.teaching_history_note = STAFF_NOTE
    return details
