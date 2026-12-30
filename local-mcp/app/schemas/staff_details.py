from enum import StrEnum

from pydantic import Field

from app.schemas.base import PrunedModel
from app.schemas.consultation import StaffConsultations
from app.schemas.schedule import ScheduleEntry
from app.schemas.staff import StaffProfile
from app.schemas.timetable import TimetableDay


class StaffInclude(StrEnum):
    TEACHING = "teaching"
    SCHEDULE = "schedule"
    THESES = "theses"
    PROGRAMS = "programs"
    BIO = "bio"
    CONSULTATIONS = "consultations"
    ACCREDITATION_COURSES = "accreditation_courses"
    TEACHING_HISTORY = "teaching_history"


class CourseYears(PrunedModel):
    course: str = Field(..., description="Предмет", examples=["Криптографија"])
    years: list[str] | None = Field(
        None,
        description="Академски години според распоредите, од - до",
        examples=[["2024/2025 - 2026/2027", "2020/2021"]],
    )
    probable_years: list[str] | None = Field(
        None,
        description=(
            "Години кога предметот не е во распоредите, според неговата страница на "
            "Moodle; веројатни"
        ),
        examples=[["2015/2016 - 2016/2017"]],
    )


class TaughtCourse(PrunedModel):
    course: str = Field(..., description="Предмет", examples=["Криптографија"])
    role: str = Field(
        ...,
        description="Улога според позицијата: professor или assistant",
        examples=["professor"],
    )
    periods: int = Field(
        ...,
        description="Неделни часови на предметот во распоредот",
        examples=[4],
    )


class AccreditationCourses(PrunedModel):
    accreditation: str = Field(..., description="Акредитација", examples=["2023"])
    courses: list[str] = Field(
        ...,
        description="Предметите за кои акредитацијата го наведува како наставник",
        examples=[["Криптографија", "Дискретна математика"]],
    )


class ThesisRoleCounts(PrunedModel):
    mentor: int = Field(0, description="Како ментор", examples=[42])
    member: int = Field(0, description="Како член на комисија", examples=[80])
    president: int = Field(
        0,
        description="Како претседател на комисија (само магистерски)",
        examples=[3],
    )


class MentoredThesis(PrunedModel):
    kind: str = Field(
        ...,
        description=(
            "bachelor (дипломска), master (магистерска) или doctoral (докторска "
            "дисертација)"
        ),
        examples=["bachelor"],
    )
    title: str = Field(..., description="Наслов на трудот")
    student: str | None = Field(None, description="Студент", examples=["Ана Анова"])
    status: str | None = Field(None, description="Статус на трудот")
    year: int | None = Field(None, description="Година", examples=[2026])


class StaffTheses(PrunedModel):
    bachelor: ThesisRoleCounts = Field(
        ..., description="Одбранети дипломски работи по улога"
    )
    master: ThesisRoleCounts = Field(
        ..., description="Одбранети магистерски трудови по улога"
    )
    doctoral: int = Field(
        0,
        description="Одбранети докторски дисертации каде е ментор",
        examples=[4],
    )
    recent_mentored: list[MentoredThesis] | None = Field(
        None,
        description="Најновите трудови каде е ментор (до 5); целосно со `find_theses`",
    )


class CoordinatedProgram(PrunedModel):
    code: str = Field(..., description="Код на програмата", examples=["BKK23_2"])
    name: str = Field(
        ...,
        description="Име на програмата",
        examples=["Безбедност, криптографија и кодирање"],
    )


class StaffDetails(PrunedModel):
    name: str = Field(..., description="Име и презиме", examples=["Весна Димитрова"])
    staff: StaffProfile | None = Field(None, description="Податоци за вработениот")
    institute: str | None = Field(
        None,
        description="Институтот на кој припаѓа",
        examples=["Институт за софтверско инженерство"],
    )
    roles: list[str] | None = Field(
        None,
        description=(
            "Функции на факултетот: во деканатската управа, раководител на институт "
            "или центар, член на ННС"
        ),
        examples=[["Продекан за настава", "Член на Наставно-научниот совет (ННС)"]],
    )
    bio: str | None = Field(
        None,
        description="Биографија од профилот на ФИНКИ (со `bio`)",
    )
    timetable: str | None = Field(
        None,
        description="Распоредот од кој се `teaching` и `schedule`",
    )
    timetable_url: str | None = Field(
        None,
        description="Неделниот распоред на лицето на timetables.finki-hub.com",
    )
    teaching: list[TaughtCourse] | None = Field(
        None,
        description="Предмети што ги држи во најновиот главен распоред (со `teaching`)",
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
    schedule: list[ScheduleEntry] | None = Field(
        None,
        description="Термини во најновиот главен распоред (со `schedule`)",
    )
    theses: StaffTheses | None = Field(
        None,
        description="Менторства и комисии, и докторски менторства (со `theses`)",
    )
    programs: list[CoordinatedProgram] | None = Field(
        None,
        description="Студиски програми што ги координира (со `programs`)",
    )
    accreditation_courses: list[AccreditationCourses] | None = Field(
        None,
        description=(
            "Предметите за кои секоја акредитација (силабусот) го наведува како "
            "наставник, најновата прва (со `accreditation_courses`). Тоа се "
            "предвидените, не нужно тие што ги држи сега; за тековните `teaching`."
        ),
    )
    teaching_history: list[CourseYears] | None = Field(
        None,
        description=(
            "Предметите што ги предавал и кои години (со `teaching_history`); "
            "за постарите години може да не е целосно"
        ),
    )
    teaching_history_note: str | None = Field(
        None, description="Напомена за `teaching_history`"
    )
    consultations: StaffConsultations | None = Field(
        None,
        description="Претстојни термини за консултации (со `consultations`)",
    )
    error: str | None = Field(
        None,
        description="Порака за грешка ако вработениот не е пронајден",
    )
    suggestions: list[str] | None = Field(
        None,
        description="Предложени имиња ако нема точно совпаѓање",
    )
