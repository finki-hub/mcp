import logging
import math
import threading
from datetime import date, datetime, time
from decimal import Decimal
from typing import Final

import psycopg
from pydantic import JsonValue

from app.schemas.query_data import QueryResult

logger = logging.getLogger(__name__)

# Runs the agent's SQL as a login that sees only the `ask` views in the
# Directus database (what its Public policy can read, built by
# finki-hub/data deploy/ask_views.py); the role itself is read-only with a statement timeout,
# and the extended protocol refuses more than one statement.

MAX_ROWS: Final = 200
_CONNECT_TIMEOUT: Final = 5
TIMEOUT_SECONDS: Final = 5
# Queries running at once; more wait for a free slot.
_slots: Final = threading.BoundedSemaphore(4)

VIEWS: Final = """\
Every view is in the schema ask, already on the search path; the schema public is \
empty.
Views made for questions (prefer these):
- current_teaching(course_id, course, staff_id, staff, role, periods): who teaches \
what this semester; role 'professor' (lectures) or 'assistant' (exercises); periods = \
weekly classes for that course.
- current_schedule(slot_id, day, day_name, starts, ends, periods, subject, course_id, \
kind, groups, room, room_id, staff): every weekly class this semester; day 1 = Monday, \
day_name lowercase ('понеделник'); starts/ends 'HH:MM' text; \
groups e.g. '2г-КН, 2г-КИ'; kind 'предавања', 'вежби' or 'предавања и вежби'; staff is a \
comma-separated list, so filter people through current_schedule_staff(slot_id, \
staff_id, staff). A class shared by several courses has no course_id; find it by \
subject with ILIKE.
- staff_directory(id, name, title, position, active, email, cabinet, institute, \
doctoral_mentor): position e.g. 'Редовен професор', 'Вонреден професор', 'Доцент', \
'Асистент докторанд', 'Демонстратор', 'Надворешен соработник', 'Професор во пензија', \
or a non-teaching department; active = still employed.
- room_directory(id, name, type, location, floor, capacity, aliases): type e.g. \
'Амфитеатар', 'Предавална' (lectures are held in both, so a question about lecture \
halls means both), 'Лабораторија'; aliases holds other spellings, including \
the timetable's, so search name and aliases or filter current_schedule.room. Several \
rooms share a number in different buildings: show location.
- program_courses(program_code, program, cycle, accreditation, program_active, \
course_id, course, study_year, semester, kind, credits, group_name, prerequisites, \
only_years): \
cycle 'first' (bachelor), \
'second' (master) or 'third' (doctoral), and bachelor and master programs share names, \
so always filter cycle; program_code is a Latin code that differs by accreditation \
(Компјутерски науки is 'KN23', 'KN18', 'KNI13'; its master's 'KN23_1'), so for an \
abbreviation like 'КН' filter on the full name (program ILIKE '%Компјутерски \
науки%'); accreditation '2011' to '2023'; kind 'mandatory' or 'elective'; \
prerequisites is text, NULL if there are none; only_years 4 (or 3) means mandatory only in the four-year (three-year) variant and \
elective in the others; for a three-year student the mandatory courses of semesters 7 \
and 8 are elective too, except 'Дипломска работа'; odd semesters are winter, even are \
summer. When a student lists the courses they passed, use this view; look their \
abbreviations up in courses.abbreviation ('СП' is 'Структурно програмирање'). A \
passed year is both its semesters: for 'all of first year' filter study_year IS \
DISTINCT FROM 1 (some rows have no semester). What they can \
take: select course, semester, kind and prerequisites of every course they have not \
passed in the semesters asked about, without filtering on prerequisites, because the \
texts often use a course's old name (course_names has them); then read each text and \
list only the met ones: 'и' or a comma needs every part, 'или' any one, brackets group, \
credits need that many earned, and some names contain 'и' ('Алгоритми и податочни \
структури'). What is left: the mandatory courses not passed, plus electives up to 240 \
credits (180 for three years). The two-year 'Стручни студии за програмирање' take 120 \
credits and have no prerequisites.
- elective_courses(program_code, program, accreditation, course_id, course, \
study_year, semester, term, credits, prerequisites, tags, recently_held, \
timetable_year, students, students_year, last_classes, mandatory_in): the electives of \
the active bachelor programs; use it for every question about which electives there \
are, by year, semester, term, tag, prerequisite or number of students, in any \
combination. program_code is e.g. 'KN23', 'SIIS23', 'PIT23', 'IMB23', 'KI23', 'SEIS23', \
'IE23', 'SSP23', or 'KN18' for accreditation 2018 (which has 'KE18' and no IE or SSP). \
The three-year variant has its own code with '_3' ('KN23_3'), because some courses \
mandatory in the four-year one, such as those of semesters 7 and 8, are electives there: use it only when the student says \
they are in three-year studies. \
term 'winter' or 'summer'. tags is a comma-separated text of: ai, math, networking, web, \
hardware, coding, security, databases, software, devops, mobile, filler (easy), delemangi \
(a personal pick of the author of FINKI Hub); find a topic by its tag, not by the \
course's name: tags ILIKE '%databases%', but ai with \
'ai' = ANY(string_to_array(tags, ',')). recently_held: the course was held the last time \
its term came round, with classes or, in some cases, only with enrolled students; it \
alone says whether a course was held, in timetable_year. students: everyone enrolled \
in the course in students_year; last_classes: the last semester with classes in the \
timetable, '2024/2025 летен', NULL if none since 2020/2021. mandatory_in: the \
programs of the same accreditation where the course is mandatory, NULL if none; '(4 г.)' or '(3 г.)' after one means only in \
its four-year or three-year variant. Most of \
its students had to take it there, so for the electives students choose most, filter on \
mandatory_in IS NULL and say that courses mandatory in some program are left out. What will be held in a \
coming semester is known only when timetable_year is that year. The rows repeat for \
each program, so without a program SELECT DISTINCT course and the columns needed \
WHERE program_code LIKE '%23'. Select recently_held and students too, and ORDER BY recently_held DESC, \
students DESC. E.g. easy third-year summer electives of КН: SELECT course, students, prerequisites, \
recently_held FROM elective_courses WHERE program_code = 'KN23' AND study_year = 3 AND \
term = 'summer' AND tags ILIKE '%filler%' ORDER BY recently_held DESC, students DESC.
- courses(id, name, abbreviation, objectives, content): content is the course's \
syllabus, its topics week by week, so search content and objectives with ILIKE to \
find which courses teach a topic, language or tool; the text is Macedonian, so \
search topics in Macedonian ('бази на податоци') and tools by name ('Python'), and \
select course names rather than the long content.
- curriculum_entries.literature: the books a syllabus lists, a JSON array of \
{title, authors, publisher, year, required}, mostly in the original language \
('Tanenbaum'). To find the courses that use a book or author: SELECT DISTINCT c.name, \
g.code AS accreditation, b->>'title' AS title FROM curriculum_entries e JOIN \
course_curricula cc ON cc.entry = e.id JOIN courses c ON c.id = cc.course JOIN \
curriculum_generations g ON g.id = e.generation CROSS JOIN LATERAL \
json_array_elements(e.literature) b WHERE g.published AND b->>'authors' ILIKE \
'%Tanenbaum%'.
- course_names(course_id, course, former_name, accreditation): every name a course \
had in each accreditation, for finding a course by an old name.
- course_students(course_id, course, academic_year, students): how many students \
enrolled in a course each year; academic_year is text, '2025/2026', and course is the \
exact name ('Бази на податоци' is not 'Напредни бази на податоци'). Courses from even \
(summer) semesters have 0 or a few students for the current academic year until that \
semester starts: until then, to rank them, or all courses, use the previous academic \
year, not max(academic_year). Say which year it is. To rank courses by students, \
list_courses with sort_by_participants is simpler.
- theses(kind, id, year, title, status, is_defended, registered, defended, \
coming_defence) and thesis_committee(kind, thesis, role, staff_id, staff): kind \
'bachelor' ('дипломска') or 'master'; role 'mentor', 'member' or 'president'; join on \
kind and id. For a topic or technology ('how many theses use React', 'who mentored \
most with Docker') use find_theses instead: it reads the abstracts too, and these \
views have only the titles. The days are 'YYYY-MM-DD' text. Count the defended \
theses of either kind with is_defended; the statuses of the two kinds differ. A bachelor thesis's year is \
when it was registered; defended is the day its defence was first shown, on or a little \
after it, and is empty for those before 26 November 2026, whose day is unknown. The \
status of one still in progress is its stage, in this order: 'Пријава', 'Прифаќање на \
темата од студентот', 'Валидирање од службата за студентски прашања', 'Одобрение од \
продекан за настава', 'Одобрение за оценка од ментор', 'Забелешки од комисија', \
'Валидирање на услови за одбрана' (the last one before the defence). A master's \
thesis has defended, and its year, or coming_defence while the defence is still ahead.
- thesis_stage_changes(thesis, title, year, status, since, days): one row for each time \
a bachelor thesis moved to another stage since 26 November 2026, seen once a day (the \
stage a thesis is at now is theses.status, not here); thesis is theses.id of kind \
'bachelor', since is 'YYYY-MM-DD' text, days is how long the thesis stayed at that \
stage, a whole number (integer, not text), null if it is still there. For how long a stage takes, use the median of \
days and say it is from the theses that entered and left that stage since 26 November \
2026: the longest waits are not in it yet.
- exam_schedule(session, course_ids, courses, title, date, starts, ends, rooms, \
by_arrangement): one row per exam or midterm; session e.g. \
'2026/2027 Зимски - Прв Колоквиум'; date 'YYYY-MM-DD' text. courses names every course \
that shares the exam, so search it with ILIKE, or use id = ANY(course_ids). title is the name in the schedule: 'INT' \
or a title only in English marks the international group, 'ССП' the students of that program. by_arrangement: \
agreed with the teacher, so it has no date.
- doctoral_dissertations(id, student_name, title, title_en, program, mentor, \
mentor_name, presented, year): defended dissertations. Find mentors by mentor_name. \
staff is the author, not the mentor.
- teaching_allocations(id, subject, semester, first_time), \
teaching_allocation_courses(allocation, course) and teaching_allocation_staff(allocation, \
staff, name, lectures, exercises, labs, english, mentoring): the faculty's own plan \
('распределба на наставата') of who teaches what since winter 2022/2023, for questions over many courses or \
teachers, for hours and for past semesters (for one course's current or last allocation \
use get_course). Join allocation = teaching_allocations.id and course = \
courses.id; find a course through that join, because subject can be an old or a joint \
name. semester is '2026-27-W' (winter) or '2026-27-S' (summer, which comes after W), so \
order by left(semester, 7), then right(semester, 1) DESC for oldest first. first_time: \
students who take the course for the first time; it belongs to the allocation, so don't \
sum it after joining the staff or the courses. With ' / ' in subject, the teachers, \
hours and first_time are for all its courses together: say so. staff is staff.id; \
search people by name. \
lectures, exercises and labs are weekly hours and can be 0. 'Демонстратор 1' or \
'Индустрија 2' is a teacher not named yet.
- research_projects(id, name, status, programme, funder, keywords, goals, page) and \
research_project_members(project, staff, name, role): the faculty's research projects \
and who works on them; role 'coordinator' or 'member'; status is 'Активен' \
for the active ones. Join project = \
research_projects.id; staff is staff.id, so search people by name. They don't say which projects look for students.
The other views mirror the public FINKI Hub (Directus) collections. They link by \
id (for example deans_office.staff = staff.id), so join them to show names. An \
academic_year in them is an id too, not a year, and not in order: join academic_years \
and use its label ('2025/2026'). They are: courses, \
course_equivalencies, course_equivalency_members, course_accreditation_staff, \
academic_years, staff, staff_openalex_profiles, institutes, \
institute_members, faculty_centers, deans_office, faculty_body_members, \
student_council, students (council members only), doctoral_dissertations, partners, \
discord_channels, discord_channel_courses, timetables, timetable_slots, exams, \
exam_sessions and others. Read \
information_schema.columns for their columns."""


def _value(value: object) -> JsonValue:
    if isinstance(value, Decimal):
        value = float(value)
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, list | tuple):
        return [_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): _value(item) for key, item in value.items()}
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    if isinstance(value, bytes):
        return value.hex()
    return str(value)


def _connect(url: str) -> psycopg.Connection:
    connection = psycopg.connect(url, connect_timeout=_CONNECT_TIMEOUT)
    connection.read_only = True
    return connection


def query_data(sql: str, url: str) -> QueryResult:
    with _slots:
        try:
            connection = _connect(url)
        except psycopg.Error:
            logger.warning("query_data could not reach the database", exc_info=True)
            return QueryResult(error="Базата моментално не е достапна.")
        try:
            with connection, connection.cursor(name="query_data") as cursor:
                connection.execute(f"set statement_timeout = '{TIMEOUT_SECONDS}s'")
                # A server-side cursor takes only a SELECT (or WITH or VALUES) and
                # sends no more rows than are fetched.
                cursor.execute(sql.strip().rstrip(";"))  # type: ignore[arg-type]
                fetched = cursor.fetchmany(MAX_ROWS + 1)
                columns = [column.name for column in cursor.description or []]
        except psycopg.errors.QueryCanceled:
            return QueryResult(
                error=f"Барањето трае подолго од {TIMEOUT_SECONDS} секунди; "
                "поедностави го."
            )
        except psycopg.Error as error:
            return QueryResult(error=error.diag.message_primary or type(error).__name__)
    return QueryResult(
        columns=columns,
        rows=[[_value(value) for value in row] for row in fetched[:MAX_ROWS]],
        truncated=len(fetched) > MAX_ROWS or None,
    )
