import json
import logging
import re
import threading
import time
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup, Tag

from app.schemas.consultation import ConsultationSlot, StaffConsultations
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

# A staff member's coming consultations, read from their public page on
# consultations.finki.ukim.mk, which lists the next three slots. Each page is
# cached for a while and saved to disk,
# so a restart while FINKI is down still has the last slots.

_HOST: Final = "consultations.finki.ukim.mk"
_PAGE_PATH: Final = re.compile(r"^/display/([A-Za-z0-9._-]+)/?$")
_TTL: Final = 15 * 60
# After a failed read the page is tried again only after this long.
_RETRY_DELAY: Final = 60
_REQUEST_TIMEOUT: Final = 10.0
# The site takes a burst of requests and then about two a second. HTTP 429 asks
# for a second of patience.
_BUSY_DELAY: Final = 1.5
_BUSY_RETRIES: Final = 3
_RESPONSE_BYTE_LIMIT: Final = 2 * 1024 * 1024
_USER_AGENT: Final = "finki-hub-mcp (+https://github.com/finki-hub/mcp)"
SKOPJE: Final = ZoneInfo("Europe/Skopje")
# How many coming slots a consultations page shows.
VISIBLE_SLOTS: Final = 3
_DATE: Final = re.compile(r"(\d{2})\.(\d{2})\.(\d{4})(?:\s*\(([^)]+)\))?")
_TIME: Final = re.compile(r"(\d{1,2}:\d{2})\s*-\s*(\d{1,2}:\d{2})")

_settings = Settings()
_lock = threading.Lock()
# How many pages are read at once, over all callers.
MAX_PARALLEL_READS: Final = 2
# Its queue is served in order, so one lookup does not wait for all of a long list.
_reads = ThreadPoolExecutor(MAX_PARALLEL_READS, "consultations")
# Refreshes saved pages one by one, so they never fill the queue above.
_refresher = ThreadPoolExecutor(1, "consultations-refresh")
# How old a saved page may be to answer about many people without a wait.
_RECENT: Final = timedelta(hours=24)
# The same for a page with a slot today, when a cancelled one matters most.
_RECENT_TODAY: Final = timedelta(hours=1)
_refreshing: set[str] = set()
_reading: dict[str, Future[StaffConsultations]] = {}
# After this many failed connections in a row the site counts as down, and no
# page is asked for until the retry delay passes.
_DOWN_AFTER: Final = 2


@dataclass
class _Site:
    failures: int = 0
    down_until: float = 0.0


_site = _Site()


@dataclass(frozen=True)
class _Entry:
    expires: float
    fetched_at: datetime
    slots: list[ConsultationSlot]
    stale: bool


_cache: dict[str, _Entry] = {}


class _ResponseTooLargeError(Exception):
    pass


class _SiteDownError(Exception):
    pass


def page_user(url: str | None) -> str | None:
    """The username of a consultations page link, or None for any other link."""
    if not url:
        return None
    parts = urlsplit(url.strip())
    if parts.hostname != _HOST:
        return None
    match = _PAGE_PATH.match(parts.path)
    return match.group(1) if match else None


def _page_url(user: str) -> str:
    return f"https://{_HOST}/display/{user}"


def _fields(card: Tag) -> dict[str, Tag]:
    fields: dict[str, Tag] = {}
    for item in card.select(".info-item"):
        label = item.find("strong")
        if label is not None:
            fields[label.get_text(strip=True)] = item
    return fields


def _value(item: Tag | None) -> str | None:
    if item is None:
        return None
    label = item.find("strong")
    if label is not None:
        label.extract()
    text = " ".join(item.get_text(" ", strip=True).split())
    return text or None


def _slot(card: Tag) -> ConsultationSlot | None:
    fields = _fields(card)
    when = _DATE.search(_value(fields.get("Датум")) or "")
    hours = _TIME.search(_value(fields.get("Време")) or "")
    if when is None or hours is None:
        return None
    day, month, year, weekday = when.groups()
    link_item = fields.get("Линк")
    anchor = link_item.find("a", href=True) if link_item is not None else None
    registered = _value(fields.get("Пријавени студенти"))
    return ConsultationSlot(
        date=f"{year}-{month}-{day}",
        day=weekday,
        start=hours.group(1).zfill(5),
        end=hours.group(2).zfill(5),
        location=_value(fields.get("Локација")),
        link=str(anchor["href"]) if anchor is not None else None,
        registered=int(registered) if registered and registered.isdigit() else None,
        note=_value(fields.get("Инструкции")),
    )


def parse_slots(html: str) -> list[ConsultationSlot]:
    soup = BeautifulSoup(html, "html.parser")
    slots = [_slot(card) for card in soup.select(".consultation-card")]
    return sorted(
        (slot for slot in slots if slot is not None),
        key=lambda slot: (slot.date, slot.start),
    )


def _fetch(user: str) -> list[ConsultationSlot]:
    headers = {"User-Agent": _USER_AGENT, "Accept": "text/html"}
    with (
        httpx.Client(headers=headers, timeout=_REQUEST_TIMEOUT) as client,
        client.stream("GET", _page_url(user), params={"lang": "mk"}) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > _RESPONSE_BYTE_LIMIT:
                raise _ResponseTooLargeError
    return parse_slots(body.decode("utf-8", errors="replace"))


def _fetch_unless_down(user: str) -> list[ConsultationSlot]:
    with _lock:
        if time.monotonic() < _site.down_until:
            raise _SiteDownError
    try:
        slots = _fetch_patiently(user)
    except httpx.TransportError:
        with _lock:
            _site.failures += 1
            if _site.failures >= _DOWN_AFTER:
                _site.down_until = time.monotonic() + _RETRY_DELAY
        raise
    except httpx.HTTPError, _ResponseTooLargeError:
        _site_answered()
        raise
    _site_answered()
    return slots


def _site_answered() -> None:
    with _lock:
        _site.failures = 0
        _site.down_until = 0.0


def _fetch_patiently(user: str) -> list[ConsultationSlot]:
    for _ in range(_BUSY_RETRIES):
        try:
            return _fetch(user)
        except httpx.HTTPStatusError as error:
            if error.response.status_code != httpx.codes.TOO_MANY_REQUESTS:
                raise
        time.sleep(_BUSY_DELAY)
    return _fetch(user)


def _snapshot_file(user: str) -> Path | None:
    directory = _settings.SNAPSHOT_DIR
    return Path(directory) / "consultations" / f"{user}.json" if directory else None


def _save(user: str, fetched_at: datetime, slots: list[ConsultationSlot]) -> None:
    path = _snapshot_file(user)
    if path is None:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        partial = path.with_suffix(f".{threading.get_ident()}.tmp")
        partial.write_text(
            json.dumps(
                {
                    "fetched_at": fetched_at.isoformat(),
                    "slots": [slot.model_dump() for slot in slots],
                }
            ),
            encoding="utf-8",
        )
        partial.replace(path)
    except OSError:
        logger.warning("Could not save the consultations of %s", user, exc_info=True)


def _read_saved(user: str) -> tuple[datetime, list[ConsultationSlot]] | None:
    path = _snapshot_file(user)
    if path is None or not path.is_file():
        return None
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
        return datetime.fromisoformat(saved["fetched_at"]), [
            ConsultationSlot.model_validate(slot) for slot in saved["slots"]
        ]
    except OSError, ValueError, KeyError, TypeError:
        logger.warning("Could not read the saved consultations of %s", user)
        return None


def _upcoming(slots: list[ConsultationSlot]) -> list[ConsultationSlot]:
    today = datetime.now(SKOPJE).date()
    return [slot for slot in slots if date.fromisoformat(slot.date) >= today]


def _result(page: str, entry: _Entry) -> StaffConsultations:
    return StaffConsultations(
        url=page,
        slots=_upcoming(entry.slots),
        updated_at=(
            entry.fetched_at.astimezone(SKOPJE).isoformat(timespec="minutes")
            if entry.stale
            else None
        ),
    )


def _cached(user: str) -> _Entry | None:
    with _lock:
        return _cache.get(user)


def get_consultations(url: str | None) -> StaffConsultations | None:
    """The coming slots on a consultations page, or None when the link is not one."""
    user = page_user(url)
    if user is None:
        return None
    page = _page_url(user)
    cached = _cached(user)
    if cached is not None and time.monotonic() < cached.expires:
        return _result(page, cached)
    with _lock:
        # Callers asking for a page that is being read share that one read.
        reading = _reading.get(user)
        if reading is None:
            reading = _reading[user] = _reads.submit(_read_once, user, page)
    return reading.result()


def recent_consultations(url: str | None) -> StaffConsultations | None:
    """The slots read in the last day, without a wait, or None if there are none.

    `updated_at` is set when they are due for `refresh_later`.
    """
    user = page_user(url)
    if user is None:
        return None
    page = _page_url(user)
    cached = _cached(user)
    if cached is not None and time.monotonic() < cached.expires:
        return _result(page, cached)
    last = (
        (cached.fetched_at, cached.slots) if cached is not None else _read_saved(user)
    )
    if last is None:
        return None
    fetched_at, slots = last
    if not _is_recent(fetched_at, slots, datetime.now(SKOPJE)):
        return None
    return _result(page, _Entry(0, fetched_at, slots, stale=True))


def _is_recent(
    fetched_at: datetime, slots: list[ConsultationSlot], now: datetime
) -> bool:
    today = now.date().isoformat()
    has_today = any(slot.date == today for slot in slots)
    if now - fetched_at > (_RECENT_TODAY if has_today else _RECENT):
        return False
    # A page shows only the next slots, so once one has ended there may be a new one.
    return not any(fetched_at < _end(slot) <= now for slot in slots)


def _end(slot: ConsultationSlot) -> datetime:
    hours, minutes = map(int, slot.end.split(":"))
    day = datetime.fromisoformat(slot.date).replace(tzinfo=SKOPJE)
    return day + timedelta(hours=hours, minutes=minutes)


def refresh_later(urls: list[str]) -> None:
    for url in urls:
        with _lock:
            if url in _refreshing:
                continue
            _refreshing.add(url)
        _refresher.submit(_refresh, url)


def _refresh(url: str) -> None:
    try:
        get_consultations(url)
    except Exception:
        logger.exception("Could not refresh %s", url)
    finally:
        with _lock:
            _refreshing.discard(url)


def _read_once(user: str, page: str) -> StaffConsultations:
    try:
        return _read(user, page)
    finally:
        with _lock:
            del _reading[user]


def _read(user: str, page: str) -> StaffConsultations:
    # Another read may have ended just before this one was asked for.
    cached = _cached(user)
    now = time.monotonic()
    if cached is not None and now < cached.expires:
        return _result(page, cached)

    try:
        slots = _fetch_unless_down(user)
    except _SiteDownError:
        # Not asked for, so the page is tried again as soon as the site is.
        retry_delay = 0
    except httpx.HTTPError, _ResponseTooLargeError:
        retry_delay = _RETRY_DELAY
        logger.warning("Could not read the consultations of %s", user, exc_info=True)
    else:
        entry = _Entry(now + _TTL, datetime.now(UTC), slots, stale=False)
        with _lock:
            _cache[user] = entry
        _save(user, entry.fetched_at, slots)
        return _result(page, entry)

    last = (
        (cached.fetched_at, cached.slots) if cached is not None else _read_saved(user)
    )
    if last is None:
        return StaffConsultations(
            url=page,
            error="Страницата за консултации моментално не е достапна.",
        )
    entry = _Entry(now + retry_delay, *last, stale=True)
    with _lock:
        _cache[user] = entry
    return _result(page, entry)
