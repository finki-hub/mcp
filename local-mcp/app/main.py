from collections import Counter
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date, time
from typing import Annotated

import anyio
from mcp.server import MCPServer
from mcp.types import CallToolResult, ToolAnnotations
from pydantic import Field
from starlette.requests import Request
from starlette.responses import PlainTextResponse

from app.schemas.announcement import (
    AnnouncementDetail,
    AnnouncementSearchResult,
    Board,
)
from app.schemas.anto import AntoQuote
from app.schemas.base import ListPage
from app.schemas.calendar import AcademicCalendar, CalendarCycle
from app.schemas.consultation import ConsultationsByDate
from app.schemas.course import (
    AccreditationYear,
    CourseList,
    CourseStatus,
    CourseTag,
    SemesterType,
    StudyProgram,
)
from app.schemas.course_details import CourseDetails, CourseInclude
from app.schemas.defense import DiplomaResult, MasterResult
from app.schemas.exam import ExamPage
from app.schemas.internship import InternshipSearchResult
from app.schemas.leadership import Leadership, LeadershipBody
from app.schemas.partner import Partner, PartnerTier
from app.schemas.payment import PaymentList
from app.schemas.query_data import QueryResult
from app.schemas.recordings import RecordedCourseList
from app.schemas.room import RoomData, RoomLocation, RoomMatch, RoomType
from app.schemas.schedule import Schedule
from app.schemas.service_status import ServiceStatusList
from app.schemas.session import ExamSessionPage
from app.schemas.staff import (
    StaffList,
    StaffTitle,
)
from app.schemas.staff_details import StaffDetails, StaffInclude
from app.schemas.stats import Stats, StatsMetric
from app.schemas.study_program import StudyCycle, StudyProgramInfo
from app.schemas.thesis_search import ThesisKind, ThesisRole, ThesisSearch
from app.schemas.timetable import (
    TimetableDay,
    TimetableEntity,
    TimetableEntry,
    TimetableLessonType,
    TimetableSummary,
)
from app.schemas.timetable_plan import TimetablePlans
from app.tools.announcement import get_announcement, search_announcements
from app.tools.anto import get_random_anto_quote
from app.tools.calendar import academic_calendar
from app.tools.consultations import list_consultations
from app.tools.course import (
    DEFAULT_COURSE_LIMIT,
    list_courses,
)
from app.tools.course_details import get_course
from app.tools.diploma import get_diploma
from app.tools.exam import DEFAULT_EXAM_LIMIT, list_exams
from app.tools.internship import DEFAULT_INTERNSHIP_LIMIT, list_internships
from app.tools.leadership import get_leadership
from app.tools.master import get_master
from app.tools.partner import list_partners
from app.tools.payment import list_payments
from app.tools.query_data import MAX_ROWS, TIMEOUT_SECONDS, VIEWS, query_data
from app.tools.recordings import list_recordings
from app.tools.room import DEFAULT_ROOM_LIMIT, get_room_data, list_rooms
from app.tools.schedule import schedule
from app.tools.service_status import list_service_status
from app.tools.session import DEFAULT_SESSION_LIMIT, list_exam_session_schedules
from app.tools.staff import list_staff
from app.tools.staff_details import get_staff
from app.tools.stats import DEFAULT_STATS_LIMIT, stats
from app.tools.study_program import list_study_programs
from app.tools.thesis_search import DEFAULT_THESIS_LIMIT, find_theses
from app.tools.timetable import (
    DEFAULT_ENTITY_LIMIT,
    DEFAULT_TIMETABLE_LIMIT,
    list_timetable_courses,
    list_timetable_entries,
    list_timetable_groups,
    list_timetable_professors,
    list_timetable_rooms,
    list_timetables,
)
from app.tools.timetable_plan import MAX_COURSES, plan_timetable
from app.utils.analytics import (
    capture_lifecycle_event,
    init_analytics,
    shutdown_analytics,
    track_tool,
)
from app.utils.client_kind import client_kind_middleware
from app.utils.settings import Settings
from app.utils.tool_result import compact_result

settings = Settings()

type _Offset = Annotated[
    int,
    Field(
        description="Број на резултати што се прескокнуваат (за следна страница).",
        ge=0,
    ),
]


def make_app(settings: Settings) -> MCPServer:
    @asynccontextmanager
    async def lifespan(_server: MCPServer) -> AsyncIterator[None]:
        init_analytics(settings)
        tools = await _server.list_tools()
        capture_lifecycle_event("server_started", properties={"tool_count": len(tools)})
        try:
            yield
        finally:
            capture_lifecycle_event("server_stopped")
            shutdown_analytics()

    mcp = MCPServer(
        "FastMCP",
        lifespan=lifespan,
        middleware=[client_kind_middleware],
    )

    @mcp.custom_route("/health", methods=["GET", "HEAD"])
    async def health_check(request: Request) -> PlainTextResponse:
        return PlainTextResponse("OK")

    @mcp.tool(
        name="list_exam_session_schedules",
        description=(
            "Враќа датотеки со распореди за испитни сесии и колоквиумски недели, "
            "најновите прво. Секоја ставка содржи ознака на сесијата и линк за "
            "преземање. Филтрирај по академска година или клучен збор (на пр. „Јуни“, "
            "„Колоквиум“) наместо да ги листаш сите. `coming` ги дава сесиите што "
            "се во тек или претстојат, со датуми и со линк ако распоредот е "
            "објавен. Кога бараната сесија е веќе помината, кажи го тоа и дај ја "
            "и претстојната сесија од `coming`. За датум, време и простории на "
            "испит по предмет користи `list_exams`."
        ),
        annotations=ToolAnnotations(
            title="Датотеки со распореди за испитни сесии",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_exam_session_schedules")
    async def list_exam_session_schedules_tool(
        *,
        academic_year: Annotated[
            str | None,
            Field(
                description="Академска година во формат ГГГГ/ГГГГ.",
                examples=["2025/2026"],
                pattern=r"^\d{4}/\d{4}$",
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од ознаката на сесијата (кирилица или латиница), на пр. "
                    "„Јуни“, „Септември“, „Колоквиум“, „Зимски“."
                ),
                examples=["Јуни", "kolokvium"],
                max_length=128,
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на резултати.", ge=1, le=100),
        ] = DEFAULT_SESSION_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, ExamSessionPage]:
        result = await anyio.to_thread.run_sync(
            lambda: list_exam_session_schedules(
                academic_year=academic_year,
                query=query,
                limit=limit,
                offset=offset,
            )
        )
        return compact_result(result)

    @mcp.tool(
        name="list_exams",
        description=(
            "Враќа испити и колоквиуми од распоредите на испитните сесии: сесија, "
            "предмет, датум, почеток и крај, простории, или дека испитот е по "
            "договор. Со `course` ги враќа испитите на еден предмет (име или "
            "кратенка, на пр. „АПС“) од оваа и минатата академска година, "
            "најновата сесија прва; со `session` "
            "сесиите чие име ги содржи сите зборови (на пр. „Јануари“ ги дава "
            "сите јануарски, „2025/2026 Јануари“ само една); "
            "со `upcoming` само идните; со `program` и `study_year` испитите на една "
            "студиска програма и година („колоквиумите за 3. година СИИС“), секој "
            "со `program_status`; во секоја сесија прво се задолжителните, па "
            "изборните, по датум. За прашање по датум или месец („на 16 "
            "јануари“) користи `date_from` и `date_to`, не `session`: колоквиумите "
            "не се во сесијата „Јануари“, а вторите зимски колоквиуми се токму во "
            "јануари („Зимски - Втор Колоквиум“), пред јануарската сесија. "
            "За „испити во јануари“ на програма користи `session` „Јануари“ со "
            "`upcoming`, не датуми; за „колоквиуми во јануари“ на програма "
            "`session` „Втор Колоквиум“ со `upcoming`. "
            "За предмет и цел јануари, јуни или септември ги враќа и испитите од "
            "таа сесија што се надвор од месецот (јануарската трае и во "
            "февруари). Со `upcoming` или датуми испитите без `program` се по датум. Без филтри "
            "го враќа распоредот на најновата сесија. "
            "Ако за некоја сесија нема испити тука, нејзиниот распоред е во "
            "`list_exam_session_schedules`. За прашање што се сменило во "
            "распоредот користи `changes`. `matched_rooms` "
            "ги дава просториите од базата (зграда, кат); за насоки до нив "
            "повикај `get_room_data` со нивното име."
        ),
        annotations=ToolAnnotations(
            title="Распоред на испити",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_exams")
    async def list_exams_tool(
        *,
        course: Annotated[
            str | None,
            Field(
                description="Име или кратенка на предметот.",
                examples=["Дискретна математика", "АПС"],
                max_length=128,
            ),
        ] = None,
        session: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од ознаката на сесијата (кирилица или латиница), на пр. "
                    "„Јануари“, „2025/2026 Јуни“, „Прв Колоквиум“. За колоквиуми "
                    "секогаш со „Колоквиум“: „Јануари“ дава само испити."
                ),
                examples=["Јануари", "2026/2027 Зимски - Прв Колоквиум"],
                max_length=128,
            ),
        ] = None,
        program: Annotated[
            StudyProgram | None,
            Field(
                description=(
                    "Само испитите по предметите на оваа студиска програма; за "
                    "прашање за година без наведена програма, прашај за неа."
                ),
                examples=["СИИС"],
            ),
        ] = None,
        study_year: Annotated[
            int | None,
            Field(
                description="Година на студии (1-4), само со `program`.",
                examples=[3],
                ge=1,
                le=4,
            ),
        ] = None,
        accreditation: Annotated[
            AccreditationYear,
            Field(description="Акредитацијата на `program`; 2023 е тековната."),
        ] = AccreditationYear.Y2023,
        upcoming: Annotated[
            bool,
            Field(
                description=(
                    "Само испитите од денес наваму; тие по договор само со `course` или `program`."
                )
            ),
        ] = False,
        changes: Annotated[
            bool,
            Field(
                description=(
                    "Наместо испитите, само промените во објавените распореди "
                    "(претстојните сесии, или тие од `session`)."
                )
            ),
        ] = False,
        date_from: Annotated[
            date | None,
            Field(
                description=(
                    "Прв ден (YYYY-MM-DD), вклучително; тие по договор само со "
                    "`course` или `program`."
                ),
                examples=["2027-01-16"],
            ),
        ] = None,
        date_to: Annotated[
            date | None,
            Field(
                description=(
                    "Последен ден (YYYY-MM-DD), вклучително; тие по договор само со "
                    "`course` или `program`."
                ),
                examples=["2027-01-16"],
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на резултати.", ge=1, le=200),
        ] = DEFAULT_EXAM_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, ExamPage]:
        result = await anyio.to_thread.run_sync(
            lambda: list_exams(
                course=course,
                session=session,
                program=program,
                study_year=study_year,
                accreditation=accreditation,
                upcoming=upcoming,
                changes=changes,
                date_from=date_from,
                date_to=date_to,
                limit=limit,
                offset=offset,
            )
        )
        return compact_result(result)

    @mcp.tool(
        name="get_random_anto_quote",
        description="Враќа случајна Анто цитата: хумористична изрека од ФИНКИ фолклорот за Анто.",
        annotations=ToolAnnotations(
            title="Случајна Анто цитата",
            destructiveHint=False,
            idempotentHint=False,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_random_anto_quote")
    async def get_random_anto_quote_tool() -> AntoQuote:
        return get_random_anto_quote()

    @mcp.tool(
        name="list_timetables",
        description=(
            "Враќа листа на распореди, најновите прво. Секоја ставка содржи ID, "
            "наслов, почетен датум, академска година и дали е активен. Обично не е "
            "потребна: другите алатки за распоред стандардно го користат моментално "
            "активниот распоред."
        ),
        annotations=ToolAnnotations(
            title="Листа на распореди",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_timetables")
    async def list_timetables_tool(
        *,
        academic_year: Annotated[
            int | None,
            Field(
                description="Почетна година на академската година (2025 = 2025/2026).",
                examples=[2025],
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на резултати.", ge=1, le=100),
        ] = DEFAULT_TIMETABLE_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, ListPage[TimetableSummary]]:
        return compact_result(
            list_timetables(academic_year=academic_year, limit=limit, offset=offset)
        )

    @mcp.tool(
        name="list_timetable_groups",
        description=(
            "Враќа групи во распоред (година на студии и студиска програма, на пр. "
            "„2г-КН“, „1y-SEIS“). Секоја ставка содржи ID и име; ID може да се "
            "користи како `group_id` во `list_timetable_entries`. Користи `query` за "
            "една програма или година."
        ),
        annotations=ToolAnnotations(
            title="Групи во распоред",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_timetable_groups")
    async def list_timetable_groups_tool(
        id: Annotated[
            str | None,
            Field(
                description=(
                    "ID на распоредот добиен од `list_timetables`. Ако не е зададено, "
                    "се користи моментално активниот распоред."
                ),
                examples=["28"],
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description="Дел од името на групата (кирилица или латиница).",
                examples=["КН", "3г", "SEIS"],
                max_length=128,
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на резултати.", ge=1, le=500),
        ] = DEFAULT_ENTITY_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, ListPage[TimetableEntity]]:
        return compact_result(
            list_timetable_groups(id, query=query, limit=limit, offset=offset)
        )

    @mcp.tool(
        name="list_timetable_professors",
        description=(
            "Враќа професори во распоред. Секоја ставка содржи ID и име; ID може да се "
            "користи како `professor_id` во `list_timetable_entries`."
        ),
        annotations=ToolAnnotations(
            title="Професори во распоред",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_timetable_professors")
    async def list_timetable_professors_tool(
        id: Annotated[
            str | None,
            Field(
                description=(
                    "ID на распоредот добиен од `list_timetables`. Ако не е зададено, "
                    "се користи моментално активниот распоред."
                ),
                examples=["28"],
            ),
        ] = None,
    ) -> list[TimetableEntity]:
        return list_timetable_professors(id)

    @mcp.tool(
        name="list_timetable_rooms",
        description=(
            "Враќа простории во распоред. Секоја ставка содржи ID и име; ID може да се "
            "користи како `room_id` во `list_timetable_entries`."
        ),
        annotations=ToolAnnotations(
            title="Простории во распоред",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_timetable_rooms")
    async def list_timetable_rooms_tool(
        id: Annotated[
            str | None,
            Field(
                description=(
                    "ID на распоредот добиен од `list_timetables`. Ако не е зададено, "
                    "се користи моментално активниот распоред."
                ),
                examples=["28"],
            ),
        ] = None,
    ) -> list[TimetableEntity]:
        return list_timetable_rooms(id)

    @mcp.tool(
        name="list_timetable_courses",
        description=(
            "Враќа предмети во распоред, секој предмет еднаш. Секоја ставка содржи ID "
            "и име; ID може да се користи како `course_id` во `list_timetable_entries` "
            "(ги враќа и предавањата и вежбите). Користи `query` за да најдеш "
            "конкретен предмет."
        ),
        annotations=ToolAnnotations(
            title="Предмети во распоред",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_timetable_courses")
    async def list_timetable_courses_tool(
        id: Annotated[
            str | None,
            Field(
                description=(
                    "ID на распоредот добиен од `list_timetables`. Ако не е зададено, "
                    "се користи моментално активниот распоред."
                ),
                examples=["28"],
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description="Дел од името на предметот (кирилица или латиница).",
                examples=["Бази на податоци", "veb"],
                max_length=256,
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на резултати.", ge=1, le=500),
        ] = DEFAULT_ENTITY_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, ListPage[TimetableEntity]]:
        return compact_result(
            list_timetable_courses(id, query=query, limit=limit, offset=offset)
        )

    @mcp.tool(
        name="list_timetable_entries",
        description=(
            "Враќа термини од распоред што ги задоволуваат зададените ID филтри "
            "(комбинирани со И). Мора да биде зададен барем еден од `group_id`, "
            "`professor_id`, `room_id` или `course_id`; инаку враќа празна листа. "
            "За тековниот распоред по име користи `schedule`; оваа е за постари "
            "и прво-неделни распореди."
        ),
        annotations=ToolAnnotations(
            title="Термини од распоред по ID филтри",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_timetable_entries")
    async def list_timetable_entries_tool(
        *,
        id: Annotated[
            str | None,
            Field(
                description=(
                    "ID на распоредот добиен од `list_timetables`. Ако не е зададено, "
                    "се користи моментално активниот распоред."
                ),
                examples=["28"],
            ),
        ] = None,
        group_id: Annotated[
            str | None,
            Field(
                description="ID на групата добиен од `list_timetable_groups`.",
                examples=["15"],
            ),
        ] = None,
        professor_id: Annotated[
            str | None,
            Field(
                description="ID на професорот добиен од `list_timetable_professors`.",
                examples=["-123"],
            ),
        ] = None,
        room_id: Annotated[
            str | None,
            Field(
                description="ID на просторијата добиен од `list_timetable_rooms`.",
                examples=["9"],
            ),
        ] = None,
        course_id: Annotated[
            str | None,
            Field(
                description=(
                    "ID на предметот добиен од `list_timetable_courses`; ги вклучува "
                    "сите типови на термини за предметот."
                ),
                examples=["30"],
            ),
        ] = None,
        day: Annotated[
            TimetableDay | None,
            Field(
                description="Ден во неделата.",
                examples=["Понеделник"],
            ),
        ] = None,
        lesson_type: Annotated[
            TimetableLessonType | None,
            Field(
                description="Тип на термин: предавање, аудиториски вежби или лабораториски вежби.",
                examples=["предавање"],
            ),
        ] = None,
        start_after: Annotated[
            str | None,
            Field(
                description="Вклучува само термини што почнуваат во или по ова време (HH:MM).",
                examples=["10:00"],
                pattern=r"^\d{2}:\d{2}$",
            ),
        ] = None,
        end_before: Annotated[
            str | None,
            Field(
                description="Вклучува само термини што завршуваат во или пред ова време (HH:MM).",
                examples=["14:00"],
                pattern=r"^\d{2}:\d{2}$",
            ),
        ] = None,
    ) -> list[TimetableEntry]:
        return list_timetable_entries(
            id=id,
            group_id=group_id,
            professor_id=professor_id,
            room_id=room_id,
            course_id=course_id,
            day=day,
            lesson_type=lesson_type,
            start_after=start_after,
            end_before=end_before,
        )

    @mcp.tool(
        name="list_courses",
        description=(
            "Враќа листа на предмети (име и кратенка) што ги задоволуваат зададените "
            "филтри (комбинирани со И). Сите филтри се опционални; користи ги за да "
            "добиеш кратка листа наместо сите предмети. Програма, статус, семестар, "
            "тип на семестар и кредити (`credits`, на пр. 5.5) се проверуваат "
            "заедно во рамки на една акредитација; "
            "предметот се вклучува ако барем една акредитација ги исполнува, а "
            "совпаднатите акредитации се прикажуваат со семестар и предуслов. Предмети "
            "без предуслов: `without_prerequisite`; предмети што бараат предмет X "
            "(„за што ми треба X“): `prerequisite`, по потреба заедно со `program` и "
            "`semester`, без `get_course` за секој предмет. Кога студентот ги "
            "набројува положените предмети и прашува што може да запише или што му "
            "останува, користи `query_data` ако е достапна. Исто и за изборни "
            "предмети по година, семестар, ознака или предуслов: таму "
            "`elective_courses` покажува и кои навистина се држеле. Предусловот често е "
            "различен во двете акредитации: ако "
            "предметот е вратен само со едната, во другата X не се бара. "
            "Филтрите за број на "
            "запишани студенти (`min_participants`, `max_participants`, "
            "`sort_by_participants`) додаваат број на запишани по предмет, така што "
            "не е потребно `get_course` за секој предмет. За најзапишани или "
            "најпопуларни предмети користи `sort_by_participants`, а не "
            "`query_data` (освен за изборни); бројот е вкупен за предметот, од сите програми и "
            "семестри, па подреди според него и кажи го тоа. Резултатот е "
            "ограничен со `limit`; ако `truncated` е true, стесни ги филтрите или "
            "користи `offset`. Детали за предмет: `get_course`. "
            "Непозната кратенка (на пр. „што е ДПНС“) провери ја тука со `query`: "
            "студентите често ги скратуваат предметите по првите букви на "
            "зборовите. Таков предмет е точно совпаѓање, и кога официјалната "
            "кратенка е друга."
        ),
        annotations=ToolAnnotations(
            title="Листа на предмети по филтри",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_courses")
    async def list_courses_tool(
        *,
        program: Annotated[
            StudyProgram | None,
            Field(
                description=(
                    "Студиска програма (прв циклус); само предмети што се нудат во "
                    "неа. Кодовите и имињата се во `list_study_programs`."
                ),
                examples=["КН"],
            ),
        ] = None,
        status: Annotated[
            CourseStatus | None,
            Field(
                description=(
                    "Статус на предметот: „задолжителен“ или „изборен“. Ако е зададена "
                    "и студиска програма, важи само за таа програма; инаку важи за која било "
                    "програма."
                ),
            ),
        ] = None,
        semester: Annotated[
            int | None,
            Field(description="Семестар (1–8).", ge=1, le=8),
        ] = None,
        semester_type: Annotated[
            SemesterType | None,
            Field(
                description=(
                    "Тип на семестар: „зимски“ (непарни семестри 1, 3, 5, 7) или "
                    "„летен“ (парни семестри 2, 4, 6, 8)."
                ),
                examples=["зимски"],
            ),
        ] = None,
        accreditation: Annotated[
            AccreditationYear | None,
            Field(
                description="Ограничи на конкретна акредитација.",
                examples=["2018", "2023"],
            ),
        ] = None,
        credits: Annotated[
            float | None,
            Field(
                description=(
                    "Број на ECTS кредити (може да е децимален, на пр. 5.5); само "
                    "предмети со точно толку кредити во акредитацијата."
                ),
                examples=[6, 5.5],
                ge=0,
            ),
        ] = None,
        without_prerequisite: Annotated[
            bool,
            Field(description="Само предмети без предуслов во акредитацијата."),
        ] = False,
        prerequisite: Annotated[
            str | None,
            Field(
                description=(
                    "Име или кратенка на предмет (или број на кредити) што се "
                    "бара како предуслов во акредитацијата."
                ),
                examples=["Бази на податоци", "АПС", "150 кредити"],
                max_length=256,
            ),
        ] = None,
        tags: Annotated[
            list[CourseTag] | None,
            Field(
                description="Тематски ознаки (тагови); предметот мора да ги содржи сите наведени.",
                examples=[["AI"]],
            ),
        ] = None,
        professors: Annotated[
            list[str] | None,
            Field(
                description="Имиња на професори; предметот мора да ги содржи сите наведени (толерантно/fuzzy совпаѓање).",
                examples=[["Димитар Трајанов"]],
            ),
        ] = None,
        assistants: Annotated[
            list[str] | None,
            Field(
                description="Имиња на асистенти; предметот мора да ги содржи сите наведени (толерантно/fuzzy совпаѓање).",
                examples=[["Ана Тодоровска"]],
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од името или кратенка на предметот (кирилица или латиница)."
                ),
                examples=["програмирање", "АПС", "bazi"],
                max_length=256,
            ),
        ] = None,
        participants_year: Annotated[
            str | None,
            Field(
                description=(
                    "Академска година (ГГГГ/ГГГГ) за бројот на запишани студенти. "
                    "Наведи година само ако е спомната во прашањето (на пр. "
                    "„2023/2024“, „годинава“ или „лани“). Во спротивно, изостави го "
                    "параметаров. "
                    "Стандардно последната година со податоци за двата семестра, а "
                    "со филтер за зимски семестар последната година. За тековната "
                    "година летните предмети имаат 0 или неколку запишани додека не "
                    "почне летниот семестар."
                ),
                examples=["2025/2026"],
                pattern=r"^\d{4}/\d{4}$",
            ),
        ] = None,
        min_participants: Annotated[
            int | None,
            Field(
                description=(
                    "Минимален број на запишани студенти (вклучително). Предметите "
                    "со 0 запишани (не се изведуваат или немаат податоци за таа "
                    "година) се изоставуваат освен ако е зададено 0."
                ),
                ge=0,
                examples=[5],
            ),
        ] = None,
        max_participants: Annotated[
            int | None,
            Field(
                description=(
                    "Максимален број на запишани студенти (вклучително). Предметите "
                    "со 0 запишани се изоставуваат освен ако `min_participants` е 0."
                ),
                ge=0,
                examples=[15],
            ),
        ] = None,
        sort_by_participants: Annotated[
            bool,
            Field(
                description=(
                    "Подреди по број на запишани студенти, најмногу прво; предметите "
                    "со 0 запишани се на крајот."
                ),
            ),
        ] = False,
        limit: Annotated[
            int,
            Field(description="Максимален број на предмети.", ge=1, le=200),
        ] = DEFAULT_COURSE_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, CourseList]:
        return compact_result(
            list_courses(
                program=program,
                status=status,
                semester=semester,
                semester_type=semester_type,
                accreditation=accreditation,
                credits=credits,
                without_prerequisite=without_prerequisite,
                prerequisite=prerequisite,
                tags=tags,
                professors=professors,
                assistants=assistants,
                query=query,
                participants_year=participants_year,
                min_participants=min_participants,
                max_participants=max_participants,
                sort_by_participants=sort_by_participants,
                limit=limit,
                offset=offset,
            )
        )

    @mcp.tool(
        name="list_study_programs",
        description=(
            "Враќа студиски програми на ФИНКИ (прв, втор и трет циклус): код, име на "
            "македонски и англиски, циклус, времетраење во години, акредитација, "
            "јазик на настава (само кога е официјално потврден), стекнато звање, "
            "вкупно ЕКТС, координатор (магистерски) и линк. Со `details` враќа и "
            "опис и правила на наставната програма (изборни предмети по тежина). "
            "За споредба не се потпирај само на имињата: кога се прашува која "
            "програма да се избере, користи `details` со `cycle` и `accreditation` "
            "„2023“, а за именувани програми `details` со `query` за секоја. "
            "Кратенката (на пр. „КН“) се користи како `program` во `list_courses`."
        ),
        annotations=ToolAnnotations(
            title="Студиски програми",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_study_programs")
    async def list_study_programs_tool(
        *,
        cycle: Annotated[
            StudyCycle | None,
            Field(
                description=(
                    "Циклус: „прв“ (додипломски), „втор“ (магистерски) или „трет“ "
                    "(докторски)."
                ),
                examples=["прв"],
            ),
        ] = None,
        accreditation: Annotated[
            AccreditationYear | None,
            Field(
                description="Година на акредитација.",
                examples=["2023"],
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од името, кодот или кратенката на програмата (кирилица или "
                    "латиница)."
                ),
                examples=["КН", "seis", "софтверско"],
                max_length=256,
            ),
        ] = None,
        details: Annotated[
            bool,
            Field(
                description=(
                    "Дали да се вклучат описот и правилата на наставната програма. "
                    "За правилата филтрите треба да дадат најмногу 5 програми, па "
                    "користи го со `query`. За споредба или избор на смер користи "
                    "го со `cycle` и `accreditation` „2023“: враќа опис на секој "
                    "смер."
                ),
            ),
        ] = False,
    ) -> Annotated[CallToolResult, list[StudyProgramInfo]]:
        programs = await anyio.to_thread.run_sync(
            lambda: list_study_programs(
                cycle=cycle,
                accreditation=accreditation,
                query=query,
                details=details,
            ),
        )
        return compact_result(programs)

    @mcp.tool(
        name="list_rooms",
        description=(
            "Враќа листа на простории (име, тип, локација) што ги задоволуваат "
            "зададените филтри (комбинирани со И). Сите филтри се опционални; "
            "резултатот е ограничен со `limit`. Детали за просторија: `get_room_data`. "
            "За слободни простории, или дали една просторија (`query`) е слободна, "
            "задај `free_on`: ги проверува резервациите во MRBS и распоредот на "
            "часови. Со `free_from` и `free_to` ги враќа просториите слободни во "
            "целиот период, само со `free_from` слободните во тој час и до кога се "
            "слободни, а без нив кога е секоја слободна тој ден."
        ),
        annotations=ToolAnnotations(
            title="Листа на простории по филтри",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_rooms")
    async def list_rooms_tool(
        type: Annotated[
            RoomType | None,
            Field(
                description=(
                    "Тип на просторијата. „Предавална“ не ги враќа амфитеатрите, а "
                    "и во нив се држат предавања: Големиот Амфитеатар е најголемиот "
                    "простор за настава."
                ),
                examples=["Лабораторија", "Кабинет"],
            ),
        ] = None,
        location: Annotated[
            RoomLocation | None,
            Field(
                description="Локација на просторијата.",
                examples=["ТМФ", "Анекс на ФЕИТ"],
            ),
        ] = None,
        floor: Annotated[
            str | None,
            Field(
                description="Кат на просторијата.",
                examples=["0", "1", "-1"],
            ),
        ] = None,
        min_capacity: Annotated[
            int | None,
            Field(
                description="Минимален капацитет на просторијата.",
                ge=0,
                examples=[40],
            ),
        ] = None,
        *,
        query: Annotated[
            str | None,
            Field(
                description="Дел од името на просторијата (кирилица или латиница).",
                examples=["амфитеатар", "b2"],
                max_length=128,
            ),
        ] = None,
        free_on: Annotated[
            date | None,
            Field(
                description=(
                    "Датум за кој се бараат слободни простории; за ден во неделата "
                    "(„во понеделник“) датумот на следниот таков ден."
                ),
                examples=["2027-01-11"],
            ),
        ] = None,
        free_from: Annotated[
            time | None,
            Field(
                description="Почеток на слободниот период; бара `free_on`.",
                examples=["12:00"],
            ),
        ] = None,
        free_to: Annotated[
            time | None,
            Field(
                description="Крај на слободниот период; бара `free_on`.",
                examples=["16:00"],
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на простории.", ge=1, le=500),
        ] = DEFAULT_ROOM_LIMIT,
        offset: _Offset = 0,
    ) -> Annotated[CallToolResult, ListPage[RoomMatch]]:
        result = await anyio.to_thread.run_sync(
            lambda: list_rooms(
                room_type=type,
                location=location,
                floor=floor,
                min_capacity=min_capacity,
                query=query,
                free_on=free_on,
                free_from=free_from,
                free_to=free_to,
                limit=limit,
                offset=offset,
            )
        )
        return compact_result(result)

    @mcp.tool(
        name="get_room_data",
        description=(
            "Враќа сите податоци за просторија: тип, локација, насоки, кат, "
            "капацитет, вработени чиј кабинет е таму и линк до MRBS распоред."
        ),
        annotations=ToolAnnotations(
            title="Податоци за просторија",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_room_data")
    async def get_room_data_tool(
        name: Annotated[
            str,
            Field(
                description=(
                    "Име на просторијата. Совпаѓањето на името е толерантно (fuzzy) и "
                    "поддржува латиница; ако нема точно совпаѓање, враќа предлози."
                ),
                examples=["Ф10", "f10", "Б2.1", "b21", "amfiteatar"],
            ),
        ],
    ) -> RoomData:
        return await anyio.to_thread.run_sync(get_room_data, name)

    @mcp.tool(
        name="list_staff",
        description=(
            "Враќа листа на вработени (наставен и ненаставен кадар) што ги "
            "задоволуваат зададените филтри (комбинирани со И), и нивниот број "
            "(`total`, по звање во `by_position`). Сите филтри се опционални. "
            "Ова е тековниот список: колку "
            "редовни професори, доценти или асистенти има ФИНКИ е `total` со "
            "`active` и `position`. Бројот на професори на ФИНКИ е збирот на "
            "редовните и вонредните; насловните, визитинг и пензионираните "
            "професори не се дел од него и се наведуваат одделно. Извештаите за самоевалуација даваат број за "
            "својот период, кој може да е поинаков."
        ),
        annotations=ToolAnnotations(
            title="Листа на вработени по филтри",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_staff")
    async def list_staff_tool(
        active: Annotated[
            bool | None,
            Field(
                description="Дали вработениот е активен или не (пензиониран).",
                examples=[True],
            ),
        ] = None,
        title: Annotated[
            StaffTitle | None,
            Field(
                description="Титула на вработениот.",
                examples=["д-р"],
            ),
        ] = None,
        position: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од позицијата или одделението на вработениот, без "
                    "разлика на големи и мали букви. Наставен кадар: Редовен "
                    "професор, Вонреден професор, Доцент, Насловен вонреден "
                    "професор, Насловен доцент, Асистент докторанд, "
                    "Демонстратор, Надворешен соработник, Визитинг професор, "
                    "Професор во пензија. Ненаставен кадар е по одделение: "
                    "Одделение за студентски прашања, Одделение за ИКТ, "
                    "Одделение за правни и општи работи, Одделение за "
                    "финансиско, сметководствено и материјално работење."
                ),
                examples=["Редовен професор", "студентски прашања", "ИКТ"],
            ),
        ] = None,
    ) -> Annotated[CallToolResult, StaffList]:
        staff = list_staff(active=active, title=title, position=position)
        return compact_result(
            StaffList(
                total=len(staff),
                truncated=False,
                items=staff,
                by_position=dict(
                    Counter(match.position or "Без звање" for match in staff)
                ),
            )
        )

    @mcp.tool(
        name="get_staff",
        description=(
            "Враќа вработен од FINKI Hub (Directus): титула, звање, е-пошта, кабинет, "
            "фотографија и линкови (и профили на OpenAlex), дали е ментор на "
            "докторски студии, институтот и функциите (деканатска управа, "
            "раководител на институт или центар, ННС), а со `include` и: `teaching` "
            "(предмети и неделни часови во најновиот главен распоред), `schedule` "
            "(неговите термини: ден, време, просторија, групи), `theses` (број на "
            "дипломски и магистерски по улога, докторски менторства и најновите "
            "менторства), `programs` "
            "(програми што ги координира), `consultations` (претстојни термини за "
            "консултации: датум, време, просторија или онлајн линк, пријавени "
            "студенти, инструкции), `bio` (биографија: образование, "
            "истражување), `accreditation_courses` (предметите за кои секоја "
            "акредитација го наведува како наставник) и `teaching_history` (што "
            "предавал секоја година, од 2008/2009). Вклучи само што ти треба."
        ),
        annotations=ToolAnnotations(
            title="Вработен со предмети, распоред и трудови",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_staff")
    async def get_staff_tool(
        name: Annotated[
            str,
            Field(
                description=(
                    "Име на вработениот; толерантно совпаѓање, поддржува латиница. "
                    "Ако е нееднозначно, враќа предлози."
                ),
                examples=["Весна Димитрова", "vesna dimitrova"],
                max_length=256,
            ),
        ],
        include: Annotated[
            list[StaffInclude] | None,
            Field(
                description=(
                    "Што да се вклучи: teaching, schedule, theses, programs, "
                    "consultations, bio, accreditation_courses, "
                    "teaching_history."
                ),
                examples=[["teaching", "schedule"]],
            ),
        ] = None,
    ) -> Annotated[CallToolResult, StaffDetails]:
        details = await anyio.to_thread.run_sync(lambda: get_staff(name, include))
        return compact_result(details)

    @mcp.tool(
        name="list_consultations",
        description=(
            "Ги враќа термините за консултации на сите активни вработени во даден "
            "период (стандардно следните 7 дена, најмногу 14): кој има консултации "
            "на кој ден, во колку часот и каде, и кој нема термин во периодот. "
            "Термините што веќе завршиле се изоставени. За "
            "термините на еден вработен користи get_staff со `consultations`."
        ),
        annotations=ToolAnnotations(
            title="Консултации по датум",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_consultations")
    async def list_consultations_tool(
        date_from: Annotated[
            date | None,
            Field(
                description="Прв ден (YYYY-MM-DD). Стандардно денес.",
                examples=["2026-12-21"],
            ),
        ] = None,
        date_to: Annotated[
            date | None,
            Field(
                description=(
                    "Последен ден (YYYY-MM-DD), вклучително. Стандардно шест дена "
                    "по првиот."
                ),
                examples=["2026-12-25"],
            ),
        ] = None,
        position: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од позицијата, без разлика на големи и мали букви, на "
                    "пример Редовен професор, Доцент или Асистент."
                ),
                examples=["Редовен професор"],
            ),
        ] = None,
    ) -> ConsultationsByDate:
        return await anyio.to_thread.run_sync(
            lambda: list_consultations(date_from, date_to, position)
        )

    if settings.ASK_DATABASE_URL:

        @mcp.tool(
            name="query_data",
            description=(
                "Извршува едно PostgreSQL SELECT барање врз јавните податоци на "
                f"ФИНКИ Хаб (само за читање, најмногу {TIMEOUT_SECONDS} секунди и "
                f"{MAX_ROWS} редови). Користи го кога одговорот бара многу записи "
                "или сложени услови: листи, табели, бројки, рангирања и споредби "
                "низ вработени, предмети, термини, простории, програми или трудови "
                "(на пример часови на сите редовни професори, слободни простории "
                "во даден термин, број на менторства, кои дипломски се одбранети "
                "во некој период, во која фаза се и колку трае фазата). За еден вработен, предмет "
                "или просторија претпочитај ги посебните алатки, а за предмети "
                "од додипломските програми од 2018 и 2023 по програма, семестар, "
                "статус, кредити или предуслов `list_courses` (магистерските, "
                "докторските и постарите се само овде). Но изборните предмети на додипломските "
                "барај ги овде, во `elective_courses`, а што може да запише или "
                "што му останува на студент со набројани положени предмети барај "
                "овде, во `program_courses`. "
                "Овде се и истражувачките проекти и кој работи на нив. "
                "Имињата се на кирилица: "
                "латиничниот внес префрли го во кирилица и барај со ILIKE и дел "
                "од името. Ако барањето врати грешка, поправи го и пробај пак; "
                "празен резултат може да е точен одговор. Погледи:\n" + VIEWS
            ),
            annotations=ToolAnnotations(
                title="SQL барање врз податоците на ФИНКИ",
                destructiveHint=False,
                idempotentHint=True,
                openWorldHint=False,
                readOnlyHint=True,
            ),
        )
        @track_tool("query_data")
        async def query_data_tool(
            sql: Annotated[
                str,
                Field(
                    description="Едно SELECT барање (може со WITH).",
                    examples=[
                        "SELECT staff, SUM(periods) AS hours FROM teaching GROUP BY staff"
                    ],
                    max_length=8000,
                ),
            ],
        ) -> QueryResult:
            return await anyio.to_thread.run_sync(
                lambda: query_data(sql, settings.ASK_DATABASE_URL)
            )

    @mcp.tool(
        name="get_leadership",
        description=(
            "Враќа тело на ФИНКИ од FINKI Hub (Directus): Деканатот (декан, "
            "продекани и секретар) или Факултетското студентско собрание (ФСС: "
            "претседател и членови), тековниот состав или составот во дадена година, "
            "со познатите години (мандати); или тековните: Деканатската управа "
            "(деканот, продеканите и раководителите на институтите), "
            "Наставно-научниот совет (ННС), институтите (раководител и членови) и "
            "центрите (раководител)."
        ),
        annotations=ToolAnnotations(
            title="Деканат, ННС, институти и студентско собрание",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_leadership")
    async def get_leadership_tool(
        body: Annotated[
            LeadershipBody,
            Field(
                description=(
                    "„деканат“ (декан, продекани и секретар, по мандати), "
                    "„студентско собрание“ (ФСС), „деканатска управа“ (тековна, "
                    "деканот и продеканите со раководителите на институтите), „ннс“ "
                    "(Наставно-научен совет), „институти“ или „центри“."
                ),
                examples=["деканат"],
            ),
        ] = LeadershipBody.DEANS_OFFICE,
        year: Annotated[
            int | None,
            Field(
                description=(
                    "Година; составот што бил на функција тогаш. Без година: тековниот. "
                    "Само за деканатот и студентското собрание."
                ),
                examples=[2021],
                ge=2000,
                le=2100,
            ),
        ] = None,
    ) -> Annotated[CallToolResult, Leadership]:
        result = await anyio.to_thread.run_sync(lambda: get_leadership(body, year))
        return compact_result(result)

    @mcp.tool(
        name="academic_calendar",
        description=(
            "Го враќа академскиот календар на ФИНКИ од објавените календари на "
            "факултетот: настава по семестри, колоквиумски недели, испитни сесии, "
            "упис на семестар, пријавување испити, неработни денови и Ден на ФИНКИ, "
            "секој со прв и последен ден (вклучително) и статус во однос на денес. "
            "Ова е изворот за официјалните периоди: кога трае испитната сесија, "
            "уписот на семестар, пријавувањето испити, наставата и колоквиумските "
            "недели, и за тековната и за минатата академска година (од 2025/26). "
            "Стандардно ги враќа настаните за прв циклус што сè уште не завршиле; "
            "така и прашање без година ја дава следната сесија. "
            "За именувана или мината академска година постави `academic_year`, а за "
            "друг период `date_from` и `date_to`. Академската "
            "2025/26 почнува есента 2025 и завршува во септември 2026, па нејзиниот "
            "летен семестар и јануарската, јунската и септемвриската сесија се во "
            "2026: јунската сесија 2025/26 е во јуни 2026, не во јуни 2025. Користи го за "
            "прашања како кога почнува или завршува семестарот или сесијата, кога "
            "бил уписот, дали е некој ден неработен и колку недели настава остануваат. "
            "list_exams ги дава само деновите на поединечните испити, "
            "не почетокот и крајот на сесијата."
        ),
        annotations=ToolAnnotations(
            title="Академски календар",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("academic_calendar")
    async def academic_calendar_tool(
        cycle: Annotated[
            CalendarCycle | None,
            Field(
                description=(
                    "Циклус: first (прв, стандардно) или second (втор, магистерски); "
                    "null за двата."
                ),
                examples=["first"],
            ),
        ] = CalendarCycle.FIRST,
        date_from: Annotated[
            date | None,
            Field(
                description=(
                    "Почеток на периодот (YYYY-MM-DD): настаните што завршуваат "
                    "пред него се изоставени. Стандардно денес. За јунска сесија "
                    "2025/26 е 2026-06-01."
                ),
                examples=["2026-10-01"],
            ),
        ] = None,
        date_to: Annotated[
            date | None,
            Field(
                description=(
                    "Крај на периодот (YYYY-MM-DD), вклучително: настаните што "
                    "почнуваат по него се изоставени. Стандардно без крај."
                ),
                examples=["2027-02-28"],
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Настанот, на пример „испитна сесија“, „јунска сесија“, "
                    "„Колоквиумска“, „Неработен“, „Божиќ“, „Упис“ или „Настава“."
                ),
                examples=["испитна сесија"],
                max_length=128,
            ),
        ] = None,
        academic_year: Annotated[
            str | None,
            Field(
                description=(
                    "Академска година во формат ГГГГ/ГГГГ: сите нејзини настани, и "
                    "поминатите. Само кога прашањето именува година или е за нешто "
                    "поминато; „Кога е јунската сесија?“ е за следната, без година."
                ),
                examples=["2025/2026"],
                pattern=r"^\d{4}/\d{4}$",
            ),
        ] = None,
    ) -> AcademicCalendar:
        return await anyio.to_thread.run_sync(
            lambda: academic_calendar(
                cycle,
                date_from=date_from,
                date_to=date_to,
                query=query,
                academic_year=academic_year,
            )
        )

    @mcp.tool(
        name="list_partners",
        description=(
            "Враќа ги тековните партнери на ФИНКИ (компании, стартапи, јавни "
            "институции и невладини организации) од порталот за партнери, по "
            "редоследот на порталот: име, ниво на партнерство и веб-страница. "
            "Компанија станува партнер со потпишување меморандум (индустриски "
            "соработник, основен, сребрен или златен) испратен на "
            "sorabotka@finki.ukim.mk; детали: "
            "https://finki.ukim.mk/za-nas/administracija-i-dokumenti/partnerstva/. За тоа каде или во која "
            "компанија да се бара пракса користи `list_internships`."
        ),
        annotations=ToolAnnotations(
            title="Партнери на ФИНКИ",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_partners")
    async def list_partners_tool(
        tier: Annotated[
            PartnerTier | None,
            Field(
                description=(
                    "Ниво: supported_by, gold (златни), silver (сребрени), basic "
                    "(партнери), startup, public_institution (јавни институции), ngo "
                    "(невладини организации) или industrial (индустриски соработници)."
                ),
                examples=["gold"],
            ),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од името на партнерот, на кирилица или латиница. Ако нема "
                    "резултат, пробај пократок дел пред да кажеш дека не е партнер."
                ),
                examples=["Netcetera"],
                max_length=128,
            ),
        ] = None,
    ) -> list[Partner]:
        return await anyio.to_thread.run_sync(lambda: list_partners(tier, query))

    @mcp.tool(
        name="list_internships",
        description=(
            "Враќа огласи за пракса објавени на ФИНКИ во последните 18 месеци, со "
            "текстот на огласот и партнерот на ФИНКИ. Користи ја секогаш кога "
            "студент прашува каде, во која компанија или со која технологија да "
            "најде пракса, или дали има нови огласи за пракса. Наведи повеќе "
            "различни компании ако ги има. За секоја кажи дали огласот е отворен "
            "(рокот не поминал), затворен (рокот поминал), веројатно затворен "
            "(`likely_closed`) или без наведен рок, со датумот на објавување; "
            "затворен оглас е сепак добра насока каде да се праша. Надомест, рок и работа од далечина кажи само ако ги пишува во "
            "огласот. За правилата и признавањето на праксата не е оваа алатка."
        ),
        annotations=ToolAnnotations(
            title="Огласи за пракса",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_internships")
    async def list_internships_tool(
        technologies: Annotated[
            list[str] | None,
            Field(
                description=(
                    "Технологии или области, со синоними, и на англиски и на "
                    "македонски, бидејќи огласите се на двата јазика. Доволно е да "
                    "се совпадне една. Празно за сите огласи."
                ),
                examples=[
                    ["full-stack"],
                    ["data science", "machine learning", "машинско учење"],
                ],
                max_length=10,
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(description="Максимален број на огласи.", ge=1, le=15, examples=[8]),
        ] = DEFAULT_INTERNSHIP_LIMIT,
    ) -> InternshipSearchResult:
        return await anyio.to_thread.run_sync(
            list_internships, technologies or [], limit
        )

    @mcp.tool(
        name="list_payments",
        description=(
            "Враќа ги уплатите што студентите ги плаќаат на ФИНКИ и УКИМ (партиципација, "
            "ИКСА, Е-УКИМ, запишување семестар, казни, испити, мирување, промена на "
            "програма, индекс, документи по дипломирање, административна такса и др.): "
            "износ, цел на дознаката, сметка на буџетскиот корисник, приходна шифра и "
            "програма, примачот (Трезор) и линк до страница на payments.finki-hub.com "
            "што ја пополнува новата уплатница (КТБ) за печатење или е-банкарство. "
            "Партиципацијата се пресметува од кредитите (цените по кредит се во "
            "`credit_prices`), а за магистерските студии е иста секој семестар "
            "(варијантите на уплатата)."
        ),
        annotations=ToolAnnotations(
            title="Уплати и уплатници",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_payments")
    async def list_payments_tool(
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од името на уплатата или варијантата; празно за сите. "
                    "Ако нема совпаѓање, се враќаат сите. По уплата за семестар се "
                    "враќаат и другите за семестарот, бидејќи се плаќаат заедно."
                ),
                examples=["ИКСА", "индекс", "испит"],
                max_length=128,
            ),
        ] = None,
    ) -> PaymentList:
        return await anyio.to_thread.run_sync(lambda: list_payments(query))

    @mcp.tool(
        name="list_recordings",
        description=(
            "Сите предмети за кои има неофицијални снимки од предавања и вежби на "
            "ФИНКИ Хаб Снимки, со вид, број и години на снимките. За прашања како „за кои "
            "предмети има снимки“. За снимките на еден предмет, по наставник и со "
            "линк, користи `get_course` со `recordings`."
        ),
        annotations=ToolAnnotations(
            title="Предмети со снимки",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_recordings")
    async def list_recordings_tool(
        semester: Annotated[
            int | None,
            Field(
                description="Само предметите од овој семестар; празно за сите.",
                ge=1,
                le=8,
                examples=[3],
            ),
        ] = None,
    ) -> RecordedCourseList:
        return await anyio.to_thread.run_sync(list_recordings, semester)

    @mcp.tool(
        name="list_service_status",
        description=(
            "Кои сервиси на ФИНКИ и УКИМ работат во моментов: Courses, iKnow, CAS, "
            "е-Документи, Молби, Дипломски, електронски наплати, Испити, GitLab, "
            "BigBlueButton, MRBS и други. Користи ја секогаш кога некој сервис не "
            "работи, не се отвора или студентот прашува дали е паднат. Се проверува "
            "секоја минута само дали страницата одговара, не дали најавата или некоја "
            "функција работи: ако сервисот одговара, проблемот може да е кај "
            "студентот или во најавата."
        ),
        annotations=ToolAnnotations(
            title="Статус на сервисите",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("list_service_status")
    async def list_service_status_tool() -> ServiceStatusList:
        return await anyio.to_thread.run_sync(list_service_status)

    @mcp.tool(
        name="get_course",
        description=(
            "Враќа предмет од FINKI Hub (Directus) по име или кратенка (на пр. „АПС“), "
            "а со `include` и: `curricula` (код, семестар, кредити, предуслови и "
            "статус по програма во секоја акредитација, а за изборен и дали се држел последниот пат), `syllabus` (цели и содржина "
            "по недели), `equivalencies` (еквивалентни предмети низ акредитациите), "
            "`enrollments` (сите запишани студенти по година), "
            "`teaching` (наставници од најновиот распоред во кој се држи), "
            "`schedule` (термини во тековниот распоред) и "
            "`programs` (магистерски програми во кои е, со вид, семестар и група) и "
            "`unlocks` (предмети за кои е предуслов, т.е. што може да се запише "
            "потоа; за одредена програма или семестар користи `list_courses` со "
            "`prerequisite`) и `discord` (линкови до каналите #чет и #материјали на "
            "предметот на Discord) и `accreditation_teachers` (наставниците што ги "
            "наведува секоја акредитација, и за предмети што не се во распоредот) и "
            "`recordings` (неофицијални снимки од предавања и вежби на ФИНКИ Хаб "
            "Снимки, по наставник и година, со линк до страницата) и `literature` "
            "(учебници и друга литература од силабусот, по акредитација) и "
            "`teaching_history` (кој го предавал предметот секоја година, од 2008/2009). "
            "Со `teaching`, `schedule`, `enrollments` или `curricula` доаѓа и `allocation`: "
            "назначените наставници и студентите што прв пат го запишале предметот, во "
            "тековниот и идните семестри, а ако ги нема, во последниот (за постари "
            "користи `query_data`). "
            "Опфаќа и магистерски предмети. Вклучи само што ти треба. "
            "Во прашање колку студенти има на „ВИ“, „БП“ и слично, кратенката е "
            "предмет: побарај ја тука со `enrollments` пред да прашаш што значи или "
            "да дадеш бројки за цел факултет."
        ),
        annotations=ToolAnnotations(
            title="Предмет со акредитации, силабус и наставници",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_course")
    async def get_course_tool(
        name: Annotated[
            str,
            Field(
                description=(
                    "Име или кратенка на предметот; толерантно совпаѓање, поддржува "
                    "латиница. Ако е нееднозначно, враќа предлози."
                ),
                examples=["Алгоритми и податочни структури", "АПС", "kriptografija"],
                max_length=256,
            ),
        ],
        include: Annotated[
            list[CourseInclude] | None,
            Field(
                description=(
                    "Што да се вклучи: curricula, syllabus, equivalencies, "
                    "enrollments, teaching, schedule, programs, unlocks, discord, "
                    "accreditation_teachers, recordings, literature, "
                    "teaching_history."
                ),
                examples=[["curricula", "teaching"]],
            ),
        ] = None,
    ) -> Annotated[CallToolResult, CourseDetails]:
        details = await anyio.to_thread.run_sync(
            lambda: get_course(name, include, settings.ASK_DATABASE_URL)
        )
        return compact_result(details)

    @mcp.tool(
        name="find_theses",
        description=(
            "Пребарува дипломски и магистерски трудови и докторски дисертации "
            "(Directus) по студент (име или индекс), вработен во комисијата и "
            "неговата улога (ментор, член, претседател), година и тема (збор од "
            "насловот или апстрактот, на пр. „React“); најновите прво. "
            "Колку трудови има на некоја тема и кој бил ментор на најмногу кажуваат "
            "`total` и `top_mentors`. Кај дисертациите е познат само менторот. "
            "Потребен е барем еден филтер. "
            "За закажани одбрани („кога е следната одбрана“) користи `upcoming`: "
            "ги враќа магистерските и докторските одбрани од денес, најблиската прва. "
            "Кај дипломските `year` е годината на пријавување, а не на одбраната: "
            "кои се одбранети во некој период барај со `query_data`. "
            "За целосни податоци за еден труд користи `get_diploma`/`get_master`."
        ),
        annotations=ToolAnnotations(
            title="Пребарување трудови по комисија, година и наслов",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("find_theses")
    async def find_theses_tool(
        *,
        staff: Annotated[
            str | None,
            Field(
                description=(
                    "Име на вработен во комисијата (ментор или член); поранешен "
                    "вработен се наоѓа како ментор."
                ),
                max_length=256,
            ),
        ] = None,
        student: Annotated[
            str | None,
            Field(
                description=(
                    "Студент: број на индекс или име (сите зборови, и на латиница)."
                ),
                max_length=256,
            ),
        ] = None,
        role: Annotated[
            ThesisRole | None,
            Field(
                description=(
                    "Улога на вработениот: mentor, member или president (само "
                    "магистерски); бара `staff`."
                ),
            ),
        ] = None,
        kind: Annotated[
            ThesisKind | None,
            Field(
                description=(
                    "bachelor (дипломски), master (магистерски) или doctoral "
                    "(докторски дисертации); стандардно сите."
                )
            ),
        ] = None,
        year: Annotated[
            int | None,
            Field(description="Година на трудот.", ge=2000, le=2100, examples=[2025]),
        ] = None,
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Дел од насловот или тема, што пократко: „Docker“, не цела "
                    "реченица. Се бара и во апстрактите."
                ),
                max_length=256,
            ),
        ] = None,
        upcoming: Annotated[
            bool,
            Field(description="Само одбрани закажани од денес натаму."),
        ] = False,
        limit: Annotated[
            int,
            Field(description="Најмногу трудови во одговорот.", ge=1, le=100),
        ] = DEFAULT_THESIS_LIMIT,
    ) -> Annotated[CallToolResult, ThesisSearch]:
        result = await anyio.to_thread.run_sync(
            lambda: find_theses(
                kind=kind,
                staff=staff,
                student=student,
                role=role,
                year=year,
                query=query,
                upcoming=upcoming,
                limit=limit,
            ),
        )
        return compact_result(result)

    @mcp.tool(
        name="stats",
        description=(
            "Враќа статистика од FINKI Hub (Directus) како подредени редови: "
            "`top_courses` (предмети со најмногу запишани во академска година; "
            "стандардно последната со запишани и во двата семестри; за „годинава“ постави "
            "`academic_year`), `theses_per_year` (одбранети трудови по година, "
            "дипломски, магистерски и докторски; со `staff` неговите менторства; дипломските се според годината на "
            "пријавување, па најновата година уште расте; колку дипломски се "
            "одбранети во некој период го дава `query_data`), "
            "`top_mentors` "
            "(најмногу менторства на одбранети трудови, по `year` и `kind`), и за тековниот распоред "
            "`teaching_load` (наставници по неделни часови) и `courses_per_teacher` "
            "(наставници по број на предмети)."
        ),
        annotations=ToolAnnotations(
            title="Статистика: запишани, трудови, менторства, оптоварување",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("stats")
    async def stats_tool(
        metric: Annotated[
            StatsMetric,
            Field(
                description=(
                    "top_courses, theses_per_year, top_mentors, teaching_load "
                    "или courses_per_teacher."
                ),
            ),
        ],
        *,
        academic_year: Annotated[
            str | None,
            Field(
                description="Академска година за `top_courses`, на пр. „2025/2026“.",
                pattern=r"^\d{4}/\d{4}$",
            ),
        ] = None,
        year: Annotated[
            int | None,
            Field(
                description="Година за `top_mentors` и `theses_per_year`.",
                ge=2000,
                le=2100,
            ),
        ] = None,
        kind: Annotated[
            ThesisKind | None,
            Field(
                description=(
                    "bachelor, master или doctoral за трудовите; стандардно сите."
                ),
            ),
        ] = None,
        staff: Annotated[
            str | None,
            Field(
                description="Вработен за `theses_per_year` (неговите менторства).",
                max_length=256,
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(
                description="Најмногу редови.",
                ge=1,
                le=200,
            ),
        ] = DEFAULT_STATS_LIMIT,
        ascending: Annotated[
            bool,
            Field(
                description=(
                    "Од најмало кон најголемо, за прашања „најмалку“; стандардно "
                    "од најголемо. Не важи за `theses_per_year`."
                ),
            ),
        ] = False,
    ) -> Annotated[CallToolResult, Stats]:
        result = await anyio.to_thread.run_sync(
            lambda: stats(
                metric,
                academic_year=academic_year,
                year=year,
                kind=kind,
                staff=staff,
                limit=limit,
                ascending=ascending,
            ),
        )
        return compact_result(result)

    @mcp.tool(
        name="schedule",
        description=(
            "Враќа термини од најновиот главен распоред на ФИНКИ (Directus) за "
            "вработен, предмет, просторија и/или група, со можен ден. Филтрите се "
            "комбинираат со И; имињата се пронаоѓаат толерантно (и кратенки на "
            "предмети, на пр. „АПС“), а при нееднозначност враќа предлози. За "
            "распоред за повеќе предмети користи `plan_timetable`. За "
            "постари или прво-неделни распореди користи ги `list_timetable_*`."
        ),
        annotations=ToolAnnotations(
            title="Распоред (кој, што, каде, кога)",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("schedule")
    async def schedule_tool(
        staff: Annotated[
            str | None,
            Field(description="Име на вработен.", max_length=256),
        ] = None,
        course: Annotated[
            str | None,
            Field(description="Име или кратенка на предмет.", max_length=256),
        ] = None,
        room: Annotated[
            str | None,
            Field(
                description="Просторија, на пр. „Б2.2“ или „315 (ТМФ)“.",
                max_length=256,
            ),
        ] = None,
        group: Annotated[
            str | None,
            Field(
                description="Група од распоредот или нејзин почеток, на пр. „2г-КН“.",
                max_length=64,
            ),
        ] = None,
        day: Annotated[
            TimetableDay | None,
            Field(description="Ден во неделата.", examples=["Среда"]),
        ] = None,
    ) -> Annotated[CallToolResult, Schedule]:
        result = await anyio.to_thread.run_sync(
            lambda: schedule(
                staff=staff, course=course, room=room, group=group, day=day
            ),
        )
        return compact_result(result)

    @mcp.tool(
        name="plan_timetable",
        description=(
            "Составува неделен распоред без преклопувања за дадени предмети, од "
            "најновиот главен распоред на ФИНКИ: предавања и вежби за секој "
            "предмет, по потреба од различни групи. Кога не може, враќа кои "
            "предмети секогаш се преклопуваат. Користи ја и за „дали ми се "
            "преклопуваат X и Y“. Не барај програма или група од студентот. За "
            "сите термини на еден предмет користи `schedule`."
        ),
        annotations=ToolAnnotations(
            title="Распоред без преклопувања",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("plan_timetable")
    async def plan_timetable_tool(
        courses: Annotated[
            list[Annotated[str, Field(max_length=256)]],
            Field(
                description="Имиња или кратенки на предметите.",
                examples=[["Бази на податоци", "АПС"]],
                min_length=1,
                max_length=MAX_COURSES,
            ),
        ],
        group: Annotated[
            str | None,
            Field(
                description=(
                    "Група од распоредот што има предност, само ако студентот ја "
                    "кажал, на пр. „3г-СИИС“."
                ),
                max_length=64,
            ),
        ] = None,
        days_off: Annotated[
            list[TimetableDay] | None,
            Field(description="Денови без настава.", examples=[["Петок"]]),
        ] = None,
        not_before: Annotated[
            str | None,
            Field(
                description="Најран почеток на час (HH:MM).",
                examples=["10:00"],
                pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
            ),
        ] = None,
        not_after: Annotated[
            str | None,
            Field(
                description="Најдоцен крај на час (HH:MM).",
                examples=["16:00"],
                pattern=r"^([01]\d|2[0-3]):[0-5]\d$",
            ),
        ] = None,
    ) -> Annotated[CallToolResult, TimetablePlans]:
        result = await anyio.to_thread.run_sync(
            lambda: plan_timetable(
                courses,
                group=group,
                days_off=days_off,
                not_before=not_before,
                not_after=not_after,
            ),
        )
        return compact_result(result)

    @mcp.tool(
        name="get_diploma",
        description=(
            "Враќа податоци за дипломска работа по име на студент или број на индекс. "
            "При нееднозначно пребарување враќа предлози."
        ),
        annotations=ToolAnnotations(
            title="Податоци за дипломска работа",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_diploma")
    async def get_diploma_tool(
        student: Annotated[
            str,
            Field(
                description=(
                    "Име на студент или број на индекс; името поддржува толерантно "
                    "совпаѓање и латиница."
                ),
                max_length=256,
            ),
        ],
    ) -> DiplomaResult:
        return await anyio.to_thread.run_sync(get_diploma, student)

    @mcp.tool(
        name="get_master",
        description=(
            "Враќа податоци за магистерски труд по име на студент или број на индекс. "
            "При нееднозначно пребарување враќа предлози."
        ),
        annotations=ToolAnnotations(
            title="Податоци за магистерски труд",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_master")
    async def get_master_tool(
        student: Annotated[
            str,
            Field(
                description=(
                    "Име на студент или број на индекс; името поддржува толерантно "
                    "совпаѓање и латиница."
                ),
                max_length=256,
            ),
        ],
    ) -> MasterResult:
        return await anyio.to_thread.run_sync(get_master, student)

    @mcp.tool(
        name="search_announcements",
        description=(
            "Ги враќа најновите огласи од огласната табла на ФИНКИ (finki.ukim.mk): "
            "рокови за упис и заверка на семестар, пријавување испити, уписни рокови, "
            "конкурси, стипендии, промени во работно време. Користи ја за прашања за "
            "тековни рокови и датуми. Со `board` ги пребарува и настаните на ФИНКИ "
            "(„настани“) и огласите за работа („работа и пракса“); за пракса користи "
            "`list_internships`. Секој "
            "резултат содржи наслов, датум, линк и извадок; за целиот текст користи "
            "get_announcement со истиот `board`."
        ),
        annotations=ToolAnnotations(
            title="Пребарување огласи од ФИНКИ",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("search_announcements")
    async def search_announcements_tool(
        query: Annotated[
            str | None,
            Field(
                description=(
                    "Клучни зборови на македонски, со кирилица или латиница. Без "
                    "барање се враќаат најновите огласи."
                ),
                max_length=256,
                examples=["упис семестар", "пријава испити", "upis semestar"],
            ),
        ] = None,
        since: Annotated[
            date | None,
            Field(
                description=(
                    "Најстар датум на објавување (YYYY-MM-DD). Стандардно 180 дена "
                    "пред денешниот датум."
                ),
                examples=["2026-09-01"],
            ),
        ] = None,
        limit: Annotated[
            int,
            Field(
                description="Максимален број на огласи.",
                ge=1,
                le=10,
                examples=[5],
            ),
        ] = 5,
        board: Annotated[
            Board,
            Field(
                description=(
                    "Која табла: „огласи“ (огласна табла), „настани“ (предавања, "
                    "натпревари, работилници и други настани) или „работа и пракса“ "
                    "(огласи за работа и пракса од компании)."
                ),
                examples=["настани"],
            ),
        ] = Board.ANNOUNCEMENTS,
    ) -> AnnouncementSearchResult:
        return await anyio.to_thread.run_sync(
            lambda: search_announcements(
                query=query, since=since, limit=limit, board=board
            ),
        )

    @mcp.tool(
        name="get_announcement",
        description=(
            "Го враќа целиот текст на оглас, настан или оглас за работа и пракса од "
            "ФИНКИ по ID (добиено од search_announcements, со истиот `board`), "
            "заедно со наслов, датум и линк."
        ),
        annotations=ToolAnnotations(
            title="Текст на оглас од ФИНКИ",
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
            readOnlyHint=True,
        ),
    )
    @track_tool("get_announcement")
    async def get_announcement_tool(
        id: Annotated[
            int,
            Field(
                description="ID на огласот.",
                ge=1,
                examples=[21653],
            ),
        ],
        board: Annotated[
            Board,
            Field(
                description=(
                    "Која табла: „огласи“ (огласна табла), „настани“ (предавања, "
                    "натпревари, работилници и други настани) или „работа и пракса“ "
                    "(огласи за работа и пракса од компании)."
                ),
                examples=["настани"],
            ),
        ] = Board.ANNOUNCEMENTS,
    ) -> AnnouncementDetail:
        return await anyio.to_thread.run_sync(get_announcement, id, board)

    return mcp


app = make_app(settings)


if __name__ == "__main__":
    app.run(
        transport="streamable-http",
        host=settings.HOST,
        port=settings.PORT,
    )
