import re
from typing import Final

from app.schemas.exam import SimilarExam
from app.utils.query_matcher import normalized_words, transliterate_and_normalize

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
    rows: list[dict],
    asked: str,
    course_id: int,
    former_names: dict[str, list[str]],
) -> list[SimilarExam] | None:
    """The exams in `rows` of other courses the asked name may stand for."""
    found: set[tuple[str, str, str, str, str]] = set()
    for row in rows:
        courses = [
            link["course"]
            for link in row.get("courses") or []
            if isinstance(link, dict) and isinstance(link.get("course"), dict)
        ]
        # A shared exam is listed as the asked course's own.
        if not row.get("date") or any(c.get("id") == course_id for c in courses):
            continue
        for course in courses:
            name = course["name"]
            if _is_similar(asked, [name, *former_names.get(name, [])]):
                found.add(
                    (
                        row["date"],
                        row.get("starts") or "",
                        name,
                        row.get("ends") or "",
                        row["session"]["name"],
                    )
                )
    return [
        SimilarExam(
            course=name,
            session=session,
            date=day,
            starts=starts or None,
            ends=ends or None,
        )
        for day, starts, name, ends, session in sorted(found)[:MAX_SIMILAR_EXAMS]
    ] or None
