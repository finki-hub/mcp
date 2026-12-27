from typing import Final

import httpx

from app.schemas.session import (
    ComingExamSession,
    ExamSessionPage,
    ExamSessionScheduleFile,
)
from app.utils.availability import skopje_today
from app.utils.http_client import get_directus_items, get_exam_sessions
from app.utils.pagination import paginate
from app.utils.query_matcher import normalized_words, transliterate_and_normalize
from app.utils.settings import Settings

DEFAULT_SESSION_LIMIT = 10

_settings = Settings()

_CALENDAR_PARAMS: Final[dict[str, str | int]] = {
    "fields": "name,starts,ends",
    "filter[cycle][_eq]": "first",
    "sort": "starts,ends,sort",
    "limit": -1,
}
# The schedules name a session by its month, the calendar by its order ("Прва
# испитна сесија"), so the two meet on the month a session starts in, or the
# one next to it when the dates move.
_SESSIONS: Final = {
    1: "Јануари",
    2: "Јануари",
    5: "Јуни",
    6: "Јуни",
    7: "Јуни",
    8: "Септември",
    9: "Септември",
}
_MIDTERMS: Final = {
    10: "Зимски - Прв Колоквиум",
    11: "Зимски - Прв Колоквиум",
    12: "Зимски - Прв Колоквиум",
    1: "Зимски - Втор Колоквиум",
    2: "Зимски - Втор Колоквиум",
    3: "Летен - Прв Колоквиум",
    4: "Летен - Прв Колоквиум",
    5: "Летен - Втор Колоквиум",
    6: "Летен - Втор Колоквиум",
}
_FIRST_MONTH: Final = 10
# Next to several unpublished sessions a link alone was read as not published too.
PUBLISHED_NOTE: Final = "Распоредот за оваа сесија е објавен (`schedule_url`)."
# Without it a model makes up the link after those of the other sessions.
UNPUBLISHED_NOTE: Final = (
    "Распоредот за оваа сесија уште не е објавен. Кажи го тоа и не давај линк."
)
_STEM_LENGTH: Final = 5


def session_name(event: str, starts: str) -> str | None:
    """The schedules' name for a calendar event; none for any other event."""
    name = event.casefold()
    year, month = int(starts[:4]), int(starts[5:7])
    if "сесија" in name:
        label = _SESSIONS.get(month)
    elif "колоквиумска" in name or "парцијални" in name:
        label = _MIDTERMS.get(month)
    else:
        return None
    first_year = year if month >= _FIRST_MONTH else year - 1
    return f"{first_year}/{first_year + 1} {label}" if label else None


def schedule_links() -> dict[str, str]:
    """The published schedules by session name, as absolute links."""
    base_url = _settings.DIRECTUS_URL.rstrip("/")
    return {
        session: f"{base_url}{link}" for session, link in get_exam_sessions().items()
    }


def _coming(links: dict[str, str], today: str) -> list[ComingExamSession]:
    try:
        events = get_directus_items("academic_calendar", _CALENDAR_PARAMS)
    except httpx.HTTPError, ValueError:
        # The schedules are still worth listing without the calendar.
        return []
    return [
        ComingExamSession(
            session=name,
            starts=event["starts"],
            ends=event["ends"],
            download_url=links.get(name),
            note=None if name in links else UNPUBLISHED_NOTE,
        )
        for event in events
        if event["ends"] >= today
        and (name := session_name(event["name"], event["starts"]))
    ]


def coming_unpublished(today: str) -> list[ComingExamSession]:
    """The coming sessions whose schedule is not published yet."""
    try:
        links = schedule_links()
    except httpx.HTTPError, ValueError:
        return []
    return [item for item in _coming(links, today) if item.download_url is None]


def _asked(
    coming: list[ComingExamSession], query: str | None
) -> list[ComingExamSession]:
    """The coming sessions the query names, by the words any of them has.

    A year or a word like "сесија" narrows nothing: "јануари 2026" is asked in
    December 2026 too, meaning the session about to start.
    """

    def has(item: ComingExamSession, stem: str) -> bool:
        return any(word.startswith(stem) for word in normalized_words(item.session))

    stems = [
        word[:_STEM_LENGTH]
        for word in normalized_words(query or "")
        if not any(char.isdigit() for char in word)
    ]
    known = [stem for stem in stems if any(has(item, stem) for item in coming)]
    return [item for item in coming if all(has(item, stem) for stem in known)]


def list_exam_session_schedules(
    *,
    academic_year: str | None = None,
    query: str | None = None,
    limit: int = DEFAULT_SESSION_LIMIT,
    offset: int = 0,
    today: str | None = None,
) -> ExamSessionPage:
    links = schedule_links()
    normalized_query = transliterate_and_normalize(query) if query else ""

    page = paginate(
        [
            ExamSessionScheduleFile(session=session, download_url=url)
            for session, url in links.items()
            if (academic_year is None or session.startswith(academic_year.strip()))
            and (
                not normalized_query
                or normalized_query in transliterate_and_normalize(session)
            )
        ],
        limit=limit,
        offset=offset,
    )
    return ExamSessionPage(
        total=page.total,
        truncated=page.truncated,
        note=page.note,
        items=page.items,
        coming=_asked(_coming(links, today or skopje_today()), query),
    )
