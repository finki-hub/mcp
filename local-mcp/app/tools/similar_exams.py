import re
from datetime import date
from typing import Final

from app.schemas.exam import Exam, SimilarExam
from app.utils.query_matcher import normalized_words, transliterate_and_normalize
from app.utils.weekdays import weekday_name

MAX_SIMILAR_EXAMS: Final = 20


def _is_similar(asked: str, names: list[str]) -> bool:
    """Whether a course is also called by the asked name with a number after it
    („Калкулус“ for „Калкулус 1“), or has the asked single word in a longer
    name („Мрежи“ for „Компјутерски мрежи“)."""
    base = transliterate_and_normalize(asked)
    numbered = re.compile(rf"{re.escape(base)} \d")
    words = normalized_words(asked)
    return any(
        numbered.fullmatch(transliterate_and_normalize(name))
        or (len(words) == 1 and words[0] in normalized_words(name))
        for name in names
    )


def similar_exams(
    exams: list[Exam],
    asked: str,
    course: str,
    former_names: dict[str, list[str]],
) -> list[SimilarExam] | None:
    """The given exams of courses other than `course` that `asked` may stand for."""
    found: set[tuple[str, str, str, str, str]] = set()
    for exam in exams:
        names = exam.courses or []
        # A shared exam is listed as the asked course's own, and a note says that
        # the slot is not a sure one or not for everyone.
        if exam.date is None or exam.note or course in names:
            continue
        found.update(
            (exam.date, exam.starts or "", name, exam.ends or "", exam.session)
            for name in names
            if _is_similar(asked, [name, *former_names.get(name, [])])
        )
    return [
        SimilarExam(
            course=name,
            session=session,
            date=day,
            day=weekday_name(date.fromisoformat(day)),
            starts=starts or None,
            ends=ends or None,
        )
        for day, starts, name, ends, session in sorted(found)[:MAX_SIMILAR_EXAMS]
    ] or None
