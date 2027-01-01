from enum import StrEnum

from pydantic import Field

from app.schemas.base import PrunedModel
from app.schemas.schedule import ScheduleEntry
from app.schemas.timetable import TimetableDay


class CourseInclude(StrEnum):
    CURRICULA = "curricula"
    SYLLABUS = "syllabus"
    EQUIVALENCIES = "equivalencies"
    ENROLLMENTS = "enrollments"
    TEACHING = "teaching"
    SCHEDULE = "schedule"
    PROGRAMS = "programs"
    UNLOCKS = "unlocks"
    DISCORD = "discord"
    ACCREDITATION_TEACHERS = "accreditation_teachers"
    RECORDINGS = "recordings"
    LITERATURE = "literature"
    TEACHING_HISTORY = "teaching_history"


class CourseYearTeachers(PrunedModel):
    year: str = Field(..., description="Академска година", examples=["2015/2016"])
    professors: list[str] | None = Field(None, description="Професори")
    assistants: list[str] | None = Field(None, description="Асистенти")
    probable_teachers: list[str] | None = Field(
        None,
        description=(
            "Предметот не е во распоредите за таа година: веројатни наставници "
            "според неговата страница на Moodle. Не се знае дали биле професори "
            "или асистенти, а може и да недостига некој"
        ),
    )


class CourseInProgram(PrunedModel):
    program: str = Field(..., description="Код на програмата", examples=["BKK23_2"])
    kind: str = Field(
        ...,
        description="mandatory (задолжителен) или elective (изборен)",
        examples=["mandatory"],
    )
    semester: int | None = Field(
        None,
        description="Семестар; за изборен препорачаниот",
        examples=[3],
    )
    group: str | None = Field(
        None,
        description=(
            "Изборна група: program_winter, program_summer, faculty_winter, "
            "faculty_summer или named"
        ),
        examples=["faculty_winter"],
    )
    code: str | None = Field(None, description="Код на предметот во програмата")


class CourseDiscordChannel(PrunedModel):
    role: str = Field(
        ...,
        description="Улогата на серверот што ги отвора каналите",
        examples=["АПС / ПАПС"],
    )
    chat: str | None = Field(
        None,
        description="Линк до каналот #чет",
        examples=["https://discord.com/channels/810997107376914444/811007810309324861"],
    )
    materials: str | None = Field(None, description="Линк до каналот #материјали")


class CourseRecordingGroup(PrunedModel):
    section: str = Field(..., description="Вид на снимките", examples=["Предавања"])
    label: str | None = Field(
        None,
        description="Наставник и/или година на снимките",
        examples=["проф. Тојтовска, 2020/2021"],
    )
    recordings: int = Field(..., description="Број на снимки", examples=[16])
    first: str | None = Field(None, description="Датум на првата снимка")
    last: str | None = Field(None, description="Датум на последната снимка")


class CourseRecordings(PrunedModel):
    available: bool = Field(
        ...,
        description=(
            "Дали предметот има страница на ФИНКИ Хаб Снимки; false значи дека "
            "таму нема снимки за него"
        ),
    )
    url: str | None = Field(None, description="Страницата со снимките на предметот")
    groups: list[CourseRecordingGroup] | None = Field(
        None, description="Снимките по вид, наставник и година"
    )
    extras: int | None = Field(
        None, description="Број на дополнителни линкови (плејлисти, задачи)"
    )
    error: str | None = Field(None, description="Ако снимките не можеа да се прочитаат")


class CourseUnlock(PrunedModel):
    course: str = Field(
        ...,
        description="Предмет чии предуслови го вклучуваат овој",
        examples=["Напредни бази на податоци"],
    )
    accreditation: str = Field(..., description="Акредитација", examples=["2023"])
    prerequisites: str = Field(
        ...,
        description="Целиот предуслов како што го пишува акредитацијата",
        examples=["Бази на податоци"],
    )


class CourseCurriculum(PrunedModel):
    accreditation: str = Field(..., description="Акредитација", examples=["2023"])
    code: str | None = Field(
        None, description="Код на предметот", examples=["F23L2W001"]
    )
    name: str | None = Field(
        None,
        description="Име во оваа акредитација, ако е различно",
    )
    semester: int | None = Field(None, description="Семестар (1-8)", examples=[3])
    credits: int | float | None = Field(
        None, description="ЕКТС кредити", examples=[6, 7.5]
    )
    available: bool | None = Field(
        None,
        description=(
            "Дали предметот сè уште може да се запише и полага по акредитацијата "
            "(секоја акредитација ги деактивира предметите по семестри)"
        ),
        examples=[True],
    )
    available_from: str | None = Field(
        None,
        description="Од кога може да се запише (YYYY-MM-DD)",
        examples=["2023-10-01"],
    )
    available_until: str | None = Field(
        None,
        description="До кога може да се полага, последен рок (YYYY-MM-DD)",
        examples=["2032-09-30"],
    )
    prerequisites: str | None = Field(
        None,
        description="Предуслови",
        examples=["Структурно програмирање"],
    )
    prerequisite_courses: list[str] | None = Field(
        None,
        description=(
            "Предметите што ги наведува `prerequisites`, со кратенките: секој од "
            "нив е предуслов, а меѓу споените со „или“ е доволен еден. Целосниот "
            "предуслов е во `prerequisites`"
        ),
        examples=[["Алгоритми и податочни структури (АПС)"]],
    )
    programs: dict[str, str] | None = Field(
        None,
        description="Статус по студиска програма (кратенка: задолжителен/изборен), без „нема“",
        examples=[{"КН": "задолжителен", "ПИТ": "изборен"}],
    )


class ElectiveOffering(PrunedModel):
    accreditation: str = Field(..., description="Акредитација", examples=["2023"])
    semester: int = Field(..., description="Семестар (1-8)", examples=[8])
    held: bool = Field(
        ..., description="Дали предметот се држел последниот пат кога бил на ред"
    )
    note: str = Field(..., description="Од што се гледа тоа")
    last_classes: str | None = Field(
        None,
        description="Последниот семестар со часови, од 2020/2021 наваму",
        examples=["2024/2025 летен"],
    )


class CourseSyllabusText(PrunedModel):
    objectives: str | None = Field(None, description="Цели на предметот")
    content: str | None = Field(
        None,
        description="Содржина (теми по недели, предавања и вежби)",
    )
    objectives_en: str | None = Field(None, description="Цели на англиски")
    content_en: str | None = Field(None, description="Содржина на англиски")


class CourseTeacher(PrunedModel):
    staff: str = Field(..., description="Наставник", examples=["Весна Димитрова"])
    role: str = Field(
        ..., description="professor или assistant", examples=["professor"]
    )
    periods: int = Field(..., description="Неделни часови", examples=[2])


class CourseAllocation(PrunedModel):
    semester: str = Field(..., description="Семестар", examples=["2026/2027 зимски"])
    subject: str = Field(
        ...,
        description=(
            "Предметот како што го пишува распределбата; ако се споени повеќе („А / "
            "Б“), наставниците и бројот на студенти се за сите заедно"
        ),
        examples=["Математика 2 / Дискретна математика"],
    )
    teachers: list[str] | None = Field(
        None, description="Назначени наставници; ги нема ако сè уште не се именувани"
    )
    first_time_students: int | None = Field(
        None, description="Студенти што прв пат го запишале предметот"
    )
    mentoring: bool | None = Field(None, description="true ако наставата е менторска")


class AccreditationTeachers(PrunedModel):
    accreditation: str = Field(..., description="Акредитација", examples=["2023"])
    staff: list[str] = Field(
        ...,
        description="Наставниците што ги наведува акредитацијата за предметот",
        examples=[["Весна Димитрова", "Александра Поповска Митровиќ"]],
    )


class CourseBook(PrunedModel):
    title: str = Field(..., description="Наслов", examples=["Computer Networks"])
    authors: str | None = Field(
        None, description="Автори", examples=["Andrew S. Tanenbaum"]
    )
    publisher: str | None = Field(None, description="Издавач", examples=["Pearson"])
    year: int | None = Field(None, description="Година на издавање", examples=[2022])
    required: bool | None = Field(
        None, description="true за задолжителна, false за дополнителна литература"
    )


class AccreditationLiterature(PrunedModel):
    accreditation: str = Field(..., description="Акредитација", examples=["2023"])
    books: list[CourseBook] = Field(..., description="Литературата од силабусот")


class CourseDetails(PrunedModel):
    name: str = Field(..., description="Име на предметот", examples=["Криптографија"])
    name_en: str | None = Field(None, description="Име на англиски")
    abbreviation: str | None = Field(None, description="Кратенка", examples=["АПС"])
    former_name: str | None = Field(
        None,
        description="Поранешното име по кое е пронајден предметот",
        examples=["Системи на знаење"],
    )
    cycle: str | None = Field(
        None,
        description="Циклус: first (додипломски) или second (магистерски)",
        examples=["second"],
    )
    status: str | None = Field(None, description="Статус", examples=["active"])
    tags: str | None = Field(None, description="Ознаки", examples=["security"])
    curricula: list[CourseCurriculum] | None = Field(
        None,
        description="Предметот во секоја акредитација (со `curricula`)",
    )
    offering: list[ElectiveOffering] | None = Field(
        None,
        description=(
            "Дали предметот се држел последниот пат, по акредитација и семестар во "
            "кои е изборен барем во една програма; во друга може да е задолжителен, "
            "види `programs` во `curricula` (со `curricula`)"
        ),
    )
    syllabus: CourseSyllabusText | None = Field(
        None,
        description="Цели и содржина од силабусот (со `syllabus`)",
    )
    equivalencies: list[list[str]] | None = Field(
        None,
        description=(
            "Групи еквивалентни предмети низ акредитациите, секој како "
            "„име (акредитација)“ (со `equivalencies`)"
        ),
        examples=[[["Алгоритми и податочни структури (2023)", "Алгоритми (2013)"]]],
    )
    enrollments: dict[str, int] | None = Field(
        None,
        description=(
            "Сите запишани студенти по академска година, и тие што го презапишале, "
            "најновата прва (со `enrollments`); колку го запишале прв пат е во "
            "`allocation`"
        ),
        examples=[{"2026/2027": 468, "2025/2026": 877}],
    )
    enrollments_note: str | None = Field(
        None,
        description="Која академска година е тековна, а која мината",
    )
    teaching_timetable: str | None = Field(
        None,
        description=(
            "Најновиот главен распоред во кој се држи предметот, од кој е `teaching` "
            "(летен предмет во зимскиот семестар го покажува минатиот летен)"
        ),
    )
    teaching: list[CourseTeacher] | None = Field(
        None,
        description="Наставници во `teaching_timetable` (со `teaching`)",
    )
    allocation: list[CourseAllocation] | None = Field(
        None,
        description=(
            "Распределбата на наставата на ФИНКИ за предметот во тековниот и "
            "идните семестри, а ако ја нема, последната (со `teaching`, `schedule`, "
            "`enrollments` или `curricula`)"
        ),
    )
    allocation_note: str | None = Field(None, description="Напомена за `allocation`")
    timetable: str | None = Field(
        None,
        description="Тековниот главен распоред, од кој е `schedule`",
    )
    schedule: list[ScheduleEntry] | None = Field(
        None,
        description="Термини во тековниот главен распоред (со `schedule`)",
    )
    classes_until: str | None = Field(
        None,
        description="Последен ден со настава според распоредот (YYYY-MM-DD); по него часовите не се одржуваат",
        examples=["2027-01-12"],
    )
    last_dates: dict[TimetableDay, str] | None = Field(
        None,
        description=(
            "Последниот датум (YYYY-MM-DD) на кој има настава за секој ден во "
            "неделата, односно датумот на последниот час во тој ден"
        ),
        examples=[{"Вторник": "2027-01-12", "Петок": "2027-01-08"}],
    )
    days_without_classes: list[str] | None = Field(
        None,
        description=(
            "Претстојни денови (YYYY-MM-DD) кога часовите од распоредот не се "
            "одржуваат: празници и колоквиумска недела без настава"
        ),
        examples=[["2027-01-01", "2027-01-06", "2027-01-07"]],
    )
    programs: list[CourseInProgram] | None = Field(
        None,
        description=(
            "Магистерските програми во кои е предметот, со вид, семестар и група "
            "(со `programs`)"
        ),
    )
    discord: list[CourseDiscordChannel] | None = Field(
        None,
        description=(
            "Каналите на предметот на Discord серверот на ФИНКИ Хаб; ги гледаат "
            "само студентите со улогата, која се избира во „Канали и улоги“ "
            "(со `discord`)"
        ),
    )
    unlocks: list[CourseUnlock] | None = Field(
        None,
        description=(
            "Предметите чии предуслови го вклучуваат овој, по акредитација (со "
            "`unlocks`). Предусловот може да бара и други предмети („и“) или да "
            "нуди замена („или“)."
        ),
    )
    unlocks_note: str | None = Field(
        None,
        description="Како да се дознае кои од `unlocks` се во програма или семестар",
    )
    accreditation_teachers: list[AccreditationTeachers] | None = Field(
        None,
        description=(
            "Наставниците што ги наведува секоја акредитација (силабусот), "
            "најновата прва (со `accreditation_teachers`). Тоа се предвидените "
            "наставници, не нужно тие што го држат сега; за тековните `teaching`."
        ),
    )
    teaching_history: list[CourseYearTeachers] | None = Field(
        None,
        description=(
            "Кој го предавал предметот по академска година, најновата прва (со "
            "`teaching_history`). Ако некоја година ја нема, нема податок кој "
            "предавал, а не дека предметот не се држел."
        ),
    )
    teaching_history_note: str | None = Field(
        None, description="Напомена за `teaching_history`"
    )
    literature: list[AccreditationLiterature] | None = Field(
        None,
        description=(
            "Литературата што ја наведува секоја акредитација (силабусот), "
            "најновата прва (со `literature`). Наставникот може да користи и друга."
        ),
    )
    recordings: CourseRecordings | None = Field(
        None,
        description=(
            "Неофицијални снимки од предавања и вежби на ФИНКИ Хаб Снимки, по "
            "наставник и година (со `recordings`)"
        ),
    )
    error: str | None = Field(None, description="Порака за грешка")
    suggestions: list[str] | None = Field(None, description="Предлози")
