"""Links to the FINKI Hub sites that open one person, room or thesis."""

import logging
from typing import Literal
from urllib.parse import quote, urlencode

from app.utils.http_client import get_timetable_detail, get_timetables

logger = logging.getLogger(__name__)

TIMETABLES_SITE = "https://timetables.finki-hub.com"
THESES_SITE = "https://theses.finki-hub.com"

_FNV_OFFSET_BASIS = 0x811C9DC5
_FNV_PRIME = 0x01000193
_BASE36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def _tidy(value: object) -> str:
    if isinstance(value, int) and not isinstance(value, bool):
        value = str(value)
    return " ".join(value.split()) if isinstance(value, str) else ""


def _latest_timetable() -> dict:
    active = [record for record in get_timetables() if not record.get("hidden")]
    latest = max(active, key=lambda record: str(record.get("dateFrom") or ""))
    return get_timetable_detail(str(latest["id"]))


def _room_number(name: str) -> str | None:
    numbers = [word for word in name.split() if word.isascii() and word.isdigit()]
    return numbers[0] if len(numbers) == 1 else None


def _timetable_name(
    view: Literal["teacher", "classroom"], name: str, names: list[str]
) -> str | None:
    target = _tidy(name).casefold()
    exact = [entity for entity in names if entity.casefold() == target]
    if exact or view == "teacher" or not (target.isascii() and target.isdigit()):
        return exact[0] if exact else None
    # A room is named by its number alone ("117" for "ЛАБ 117"), as on the site.
    numbered = [entity for entity in names if _room_number(entity) == target]
    return numbered[0] if len(numbered) == 1 else None


def timetable_urls(
    view: Literal["teacher", "classroom"], names: list[str]
) -> list[str | None]:
    """Each person's or room's timetable, when the latest timetable has them."""
    try:
        key = "teachers" if view == "teacher" else "classrooms"
        listed = [
            _tidy(entity.get("name")) for entity in _latest_timetable().get(key, [])
        ]
    except Exception:
        logger.warning("Timetable links unavailable", exc_info=True)
        return [None for _ in names]
    found = [_timetable_name(view, name, listed) for name in names]
    return [
        None
        if entity is None
        else f"{TIMETABLES_SITE}/?{urlencode({'view': view, 'entity': entity}, quote_via=quote)}"
        for entity in found
    ]


def timetable_url(view: Literal["teacher", "classroom"], name: str) -> str | None:
    return timetable_urls(view, [name])[0]


def _thesis_key(student: str, title: str, mentor: str) -> str:
    """The site's thesis key: 32-bit FNV-1a of the tidied parts, in base 36."""
    value = _FNV_OFFSET_BASIS
    for char in "\n".join(_tidy(part) for part in (student, title, mentor)):
        value = ((value ^ ord(char)) * _FNV_PRIME) & 0xFFFFFFFF
    digits = ""
    while True:
        value, digit = divmod(value, 36)
        digits = _BASE36[digit] + digits
        if value == 0:
            return digits


_THESIS_PAGES = {"bachelor": "/", "master": "/masters", "doctoral": "/doctoral"}


def thesis_url(
    kind: str,
    *,
    title: object,
    student: object,
    student_index: object,
    mentor: object,
) -> str | None:
    """The thesis opened on the theses site, which lists it under its mentor."""
    page = _THESIS_PAGES.get(kind)
    if page is None or not _tidy(title) or not _tidy(student) or not _tidy(mentor):
        return None
    # The bachelor and master catalogs name the student with their index.
    shown = (
        f"{_tidy(student_index)} - {_tidy(student)}"
        if kind != "doctoral" and _tidy(student_index)
        else _tidy(student)
    )
    key = _thesis_key(shown, _tidy(title), _tidy(mentor))
    return f"{THESES_SITE}{page}?thesis={key}"
