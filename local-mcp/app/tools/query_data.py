import logging
from datetime import date, datetime, time
from decimal import Decimal
from typing import Final

import psycopg
from pydantic import JsonValue

from app.schemas.query_data import QueryResult
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

# Runs the agent's SQL as a login that sees only the read-only `ask` views in
# the Directus database; the role itself is read-only with a statement timeout,
# and the extended protocol refuses more than one statement.

MAX_ROWS: Final = 200
_CONNECT_TIMEOUT: Final = 5
_TIMEOUT_SECONDS: Final = 5
_settings = Settings()

VIEWS: Final = """\
- staff(id, name, title, position, active, email, cabinet, institute, doctoral_mentor): \
position e.g. 'Редовен професор', 'Вонреден професор', 'Доцент', 'Асистент докторанд', \
'Демонстратор', 'Надворешен соработник', 'Професор во пензија', or a non-teaching \
department such as 'Одделение за студентски прашања'. active = still employed.
- courses(id, name, abbreviation, name_en, degree_cycle, status)
- teaching(course_id, course, staff_id, staff, role, periods): who teaches what in the \
current semester; role 'professor' (lectures) or 'assistant' (exercises); periods = \
weekly classes for that course.
- schedule(slot_id, day, day_name, starts, ends, periods, subject, course_id, kind, \
groups, room, room_id, staff): every weekly class this semester. day 1 = Monday; \
starts/ends 'HH:MM' text; kind 'предавања', 'вежби' or 'предавања и вежби'; room is \
the timetable's room name; staff is a comma-separated list, so filter people through \
schedule_staff.
- schedule_staff(slot_id, staff_id, staff)
- rooms(id, name, type, location, floor, capacity, aliases): type e.g. 'Амфитеатар', \
'Предавална', 'Лабораторија', 'Кабинет'. aliases holds other spellings, including the \
timetable's (schedule.room), so search name and aliases, or filter schedule.room. \
Several rooms share a number in different buildings: show location.
- program_courses(program_code, program, cycle, accreditation, program_active, \
course_id, course, semester, kind, credits, group_name): study programs and their \
courses. cycle 'first' (bachelor), 'second' (master), 'third' (doctoral); bachelor and \
master programs can share a name, so always filter cycle. accreditation '2011', '2013', \
'2018' or '2023'; kind 'mandatory' or 'elective'; program_code e.g. KN23.
- theses(kind, id, year, title, status, date): kind 'bachelor' or 'master'; a \
defended bachelor thesis has status 'Одбрана'.
- thesis_committee(kind, thesis, role, staff_id, staff): role 'mentor', 'member' or \
'president' (master only); join on kind and thesis = theses.id.
- exams(session, course_id, course, date, starts, ends, rooms): exam and midterm \
schedules; session e.g. '2026/2027 Зимски - Прв Колоквиум'; date 'YYYY-MM-DD' text."""


def _value(value: object) -> JsonValue:
    if value is None or isinstance(value, bool | int | float | str):
        return value
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value)


def query_data(sql: str) -> QueryResult:
    try:
        with (
            psycopg.connect(
                _settings.ASK_DATABASE_URL, connect_timeout=_CONNECT_TIMEOUT
            ) as connection,
            connection.cursor() as cursor,
        ):
            connection.read_only = True
            cursor.execute(f"set statement_timeout = '{_TIMEOUT_SECONDS}s'")
            cursor.execute(sql.strip().rstrip(";"))  # type: ignore[arg-type]
            if cursor.description is None:
                return QueryResult(error="Дозволено е само SELECT барање.")
            fetched = cursor.fetchmany(MAX_ROWS + 1)
            columns = [column.name for column in cursor.description]
    except psycopg.errors.QueryCanceled:
        return QueryResult(
            error=f"Барањето трае подолго од {_TIMEOUT_SECONDS} секунди; поедностави го."
        )
    except psycopg.OperationalError:
        logger.warning("query_data could not reach the database", exc_info=True)
        return QueryResult(error="Базата моментално не е достапна.")
    except psycopg.Error as error:
        return QueryResult(error=error.diag.message_primary or type(error).__name__)
    return QueryResult(
        columns=columns,
        rows=[[_value(value) for value in row] for row in fetched[:MAX_ROWS]],
        truncated=len(fetched) > MAX_ROWS or None,
    )
