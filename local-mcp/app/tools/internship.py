import logging
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Final

from app.schemas.announcement import Board
from app.schemas.internship import Internship, InternshipSearchResult
from app.tools.partner import list_partners
from app.utils.announcements_client import (
    AnnouncementRecord,
    get_announcement_snapshot,
)
from app.utils.query_matcher import transliterate_and_normalize

logger = logging.getLogger(__name__)

DEFAULT_INTERNSHIP_LIMIT: Final = 8
# Companies repeat their internships yearly: a closed one tells where to ask.
_LOOKBACK: Final = timedelta(days=548)
_CURRENT: Final = timedelta(days=90)
_HEAD_LENGTH: Final = 1500
_TAIL_LENGTH: Final = 600
# "Добри пракси" are best practices.
_INTERNSHIP: Final = re.compile(
    r"(?<!добри )(?<!добрите )пракс|практикант|практична (?:настава|работа)"
    r"|\bintern(?:s|ships?)?\b|\bco-?op\b"
)
_ADDRESS: Final = re.compile(r"\S*(?:://|www\.|@)\S*")
# Written as one word, two or with a hyphen.
_COMPOUND: Final = re.compile(r"\b(full|front|back)[-\s](stack|end)\b", re.IGNORECASE)
_SEPARATORS: Final = re.compile(r"[-\s]+")
_PARENTHESES: Final = re.compile(r"[()]")
# Names this short (Go, QA, A1) also occur as ordinary words.
_SHORT_NAME: Final = 2


def _today() -> date:
    return datetime.now(UTC).date()


def _is_internship(record: AnnouncementRecord) -> bool:
    # Other ads mention an internship in passing: as experience or a benefit.
    opening = record.text[:_HEAD_LENGTH].casefold()
    return bool(
        _INTERNSHIP.search(record.title.casefold()) or _INTERNSHIP.search(opening)
    )


def _mentions(text: str, name: str) -> bool:
    """A whole word; the words of a longer name also joined or hyphenated."""
    words = [re.escape(word) for word in _SEPARATORS.split(name) if word]
    if not words:
        return False
    # \w alone would find C in C# and Java in JavaScript.
    start = "" if name.startswith(".") else r"(?<![\w.])"
    pattern = start + r"[-\s]?".join(words) + r"(?![\w#+])"
    return re.search(pattern, text) is not None


def _mentions_any(text: str, technologies: Sequence[str]) -> bool:
    text = _COMPOUND.sub(r"\1\2", _ADDRESS.sub(" ", text))
    folded = text.casefold()
    return any(
        # "go deeper" is not Go.
        _mentions(text, technology.upper()) or _mentions(text, technology.capitalize())
        if len(technology) <= _SHORT_NAME
        else _mentions(folded, technology)
        for technology in technologies
    )


def _squashed(text: str) -> str:
    return _SEPARATORS.sub("", transliterate_and_normalize(text))


def _partner_names() -> list[str]:
    try:
        return [partner.name for partner in list_partners()]
    except Exception:
        logger.warning("Partners unavailable for the internships", exc_info=True)
        return []


def _partner_in(text: str, partners: Sequence[str], shortest: int) -> str | None:
    normalized_text = transliterate_and_normalize(text)
    squashed_text = _squashed(text)
    for partner in partners:
        # "Матрикс Глобал (crazy labs)" is known by either name.
        for name in _PARENTHESES.split(partner):
            normalized = transliterate_and_normalize(name)
            if len(normalized) < shortest:
                continue
            if _mentions(normalized_text, normalized) or (
                " " in normalized and _squashed(name) in squashed_text
            ):
                return partner
    return None


def _partner_of(record: AnnouncementRecord, partners: Sequence[str]) -> str | None:
    # The title names the company; the text may also name its clients.
    return _partner_in(record.title, partners, _SHORT_NAME) or _partner_in(
        record.text, partners, _SHORT_NAME + 1
    )


def _is_old(record: AnnouncementRecord, today: date) -> bool:
    return today - record.published > _CURRENT


def _shortened(text: str) -> str:
    """The start says what the internship is, the end when and how to apply."""
    if len(text) <= _HEAD_LENGTH + _TAIL_LENGTH:
        return text
    return f"{text[:_HEAD_LENGTH].rstrip()}\n…\n{text[-_TAIL_LENGTH:].lstrip()}"


def list_internships(
    technologies: Sequence[str] = (),
    limit: int = DEFAULT_INTERNSHIP_LIMIT,
) -> InternshipSearchResult:
    """Internship ads of the last 18 months that mention any of the technologies."""
    snapshot = get_announcement_snapshot(Board.JOBS)
    today = _today()
    since = today - _LOOKBACK
    records = sorted(
        (
            record
            for record in snapshot.records
            if record.published >= since and _is_internship(record)
        ),
        key=lambda record: (record.published, record.id),
        reverse=True,
    )
    wanted = [
        word
        for item in technologies
        if (word := _COMPOUND.sub(r"\1\2", item).casefold().strip())
    ]
    matching = [
        record
        for record in records
        if _mentions_any(f"{record.title}\n{record.text}", wanted)
    ]
    # Current ads first, then an internship for the technology before one that
    # only mentions it.
    matching.sort(
        key=lambda record: (
            _is_old(record, today),
            not _mentions_any(record.title, wanted),
        )
    )
    matched = bool(matching) or not wanted
    found = matching or records
    partners = _partner_names() if found else []
    return InternshipSearchResult(
        matched=matched,
        total=len(matching) if wanted else len(records),
        internships=[
            Internship(
                id=record.id,
                title=record.title,
                published=record.published,
                likely_closed=_is_old(record, today) or None,
                url=record.url,
                partner=_partner_of(record, partners),
                text=_shortened(record.text),
            )
            for record in found[:limit]
        ],
        fetched_at=snapshot.fetched_at,
        stale=snapshot.stale,
    )
