import json
import logging
import re
import threading
import time
from datetime import date, datetime
from typing import Final
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup, Tag

logger = logging.getLogger(__name__)

# When each room is booked on a day, read from the public pages of
# mrbs.finki.ukim.mk only when asked for. A page shows one area, a group of
# rooms. Only rooms and times are read: a booking's title can name a student.

_HOST: Final = "mrbs.finki.ukim.mk"
MRBS_URL: Final = f"https://{_HOST}"
_TTL: Final = 10 * 60
# After a failed read the page is tried again only after this long.
_RETRY_DELAY: Final = 60
_REQUEST_TIMEOUT: Final = 10.0
# For the whole page, which the timeout above does not limit.
_DEADLINE: Final = 20.0
_RESPONSE_BYTE_LIMIT: Final = 2 * 1024 * 1024
_USER_AGENT: Final = "finki-hub-mcp (+https://github.com/finki-hub/mcp)"
_SKOPJE: Final = ZoneInfo("Europe/Skopje")
_NUMBER: Final = re.compile(r"\d+")

type Period = tuple[str, str]
"""A start and an end as HH:MM."""
type Bookings = dict[int, list[Period]]
"""The booked periods of each room of an area, by the room's MRBS number."""


class MrbsUnavailableError(Exception):
    pass


_lock = threading.Lock()
# By area and day: until when it holds, and the bookings, or None after a failure.
_cache: dict[tuple[int, date], tuple[float, Bookings | None]] = {}


def mrbs_room(url: str | None) -> tuple[int, int] | None:
    """The area and room numbers in a room's MRBS link."""
    parts = urlsplit((url or "").strip())
    if parts.hostname != _HOST:
        return None
    query = parse_qs(parts.query)
    area, room = query.get("area", [""])[0], query.get("room", [""])[0]
    if not (_NUMBER.fullmatch(area) and _NUMBER.fullmatch(room)):
        return None
    return int(area), int(room)


def _clock(epoch: int, day: date) -> str:
    moment = datetime.fromtimestamp(epoch, _SKOPJE)
    return moment.strftime("%H:%M") if moment.date() == day else "24:00"


def _day_table(html: str, day: date) -> tuple[Tag, list[list[int]], list[Tag]]:
    """The head of a day page's table, its slots of time and their rows."""
    soup = BeautifulSoup(html, "html.parser")
    head = soup.select_one("table#day_main > thead")
    if head is None:
        msg = "The page has no day table"
        raise ValueError(msg)
    slots: list[list[int]] = json.loads(str(head["data-slots"]))[0]
    if datetime.fromtimestamp(slots[0][0], _SKOPJE).date() != day:
        msg = "The page shows another day"
        raise ValueError(msg)
    return head, slots, soup.select("table#day_main > tbody > tr")


def parse_day(html: str, day: date) -> Bookings:
    """The bookings on an area's day page.

    A row is a slot of time and a column a room. A booking spans the rows it
    lasts, which therefore have no cell of their own for that room.
    """
    head, slots, rows = _day_table(html, day)
    rooms = [int(str(cell["data-room"])) for cell in head.select("th[data-room]")]
    bookings: Bookings = {room: [] for room in rooms}
    # The first row in which each room has a cell again.
    resumes = dict.fromkeys(rooms, 0)
    for at, (slot, row) in enumerate(zip(slots, rows, strict=True)):
        with_cell = [room for room in rooms if resumes[room] <= at]
        cells = row.find_all("td", recursive=False)
        for room, cell in zip(with_cell, cells, strict=True):
            resumes[room] = at + int(str(cell.get("rowspan") or 1))
            if "booked" in (cell.get("class") or []):
                ends = slots[resumes[room] - 1][1]
                bookings[room].append((_clock(slot[0], day), _clock(ends, day)))
    return bookings


def _fetch(area: int, day: date) -> Bookings:
    params: dict[str, str | int] = {
        "view": "day",
        "area": area,
        "year": day.year,
        "month": day.month,
        "day": day.day,
    }
    headers = {"User-Agent": _USER_AGENT, "Accept": "text/html"}
    with (
        httpx.Client(headers=headers, timeout=_REQUEST_TIMEOUT) as client,
        client.stream("GET", f"{MRBS_URL}/index.php", params=params) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        deadline = time.monotonic() + _DEADLINE
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > _RESPONSE_BYTE_LIMIT:
                msg = "The page is too large"
                raise ValueError(msg)
            if time.monotonic() > deadline:
                msg = "The page took too long"
                raise TimeoutError(msg)
    return parse_day(body.decode("utf-8", errors="replace"), day)


def get_bookings(area: int, day: date) -> Bookings:
    """An area's bookings on a day, at most ten minutes old."""
    key = (area, day)
    now = time.monotonic()
    with _lock:
        cached = _cache.get(key)
    if cached is None or now >= cached[0]:
        bookings: Bookings | None = None
        try:
            bookings = _fetch(area, day)
        # A changed page fails in its own ways, and none may pass as "free".
        except Exception:
            logger.warning("Could not read MRBS area %s", area, exc_info=True)
        cached = (now + (_RETRY_DELAY if bookings is None else _TTL), bookings)
        with _lock:
            for old in [each for each, (until, _) in _cache.items() if until <= now]:
                del _cache[old]
            _cache[key] = cached
    if cached[1] is None:
        raise MrbsUnavailableError
    return cached[1]
