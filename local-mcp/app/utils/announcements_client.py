import json
import logging
import math
import threading
import time
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import httpx
from pydantic import TypeAdapter

from app.schemas.announcement import AnnouncementPayload, Board
from app.utils.html_text import html_to_text
from app.utils.query_matcher import normalized_words
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

_SNAPSHOT_TTL: Final = 15 * 60
_RETRY_DELAY: Final = 60
_SNAPSHOT_PAGES: Final = 2
_PAGE_SIZE: Final = 100
_REQUEST_TIMEOUT: Final = 20.0
_RESPONSE_BYTE_LIMIT: Final = 8 * 1024 * 1024
_USER_AGENT: Final = "finki-hub-mcp (+https://github.com/finki-hub/mcp)"
_FIELDS: Final = "id,date,modified,link,title,content"
_PAYLOADS: Final = TypeAdapter(list[AnnouncementPayload])

_settings = Settings()


def board_url(board: Board) -> str:
    """The WordPress REST collection of a board."""
    return {
        Board.ANNOUNCEMENTS: _settings.FINKI_ANNOUNCEMENTS_API_URL,
        Board.EVENTS: _settings.FINKI_EVENTS_API_URL,
        Board.JOBS: _settings.FINKI_JOBS_API_URL,
    }[board]


class AnnouncementsUnavailableError(RuntimeError):
    def __str__(self) -> str:
        return "Огласната табла моментално не е достапна."


class _ResponseTooLargeError(ValueError):
    def __str__(self) -> str:
        return f"response exceeds {_RESPONSE_BYTE_LIMIT} bytes"


@dataclass(frozen=True, slots=True)
class AnnouncementRecord:
    id: int
    title: str
    text: str
    published: date
    modified: date
    url: str
    title_words: frozenset[str]
    body_words: frozenset[str]


@dataclass(frozen=True, slots=True)
class AnnouncementSnapshot:
    records: tuple[AnnouncementRecord, ...]
    fetched_at: datetime
    stale: bool


def short_link(link: str, id: int) -> str:
    """WordPress short link: models copying a long slug drop words and break the link."""
    parts = urlsplit(link)
    return f"{parts.scheme}://{parts.netloc}/?p={id}"


def _to_record(payload: AnnouncementPayload) -> AnnouncementRecord:
    title = " ".join(html_to_text(payload.title.rendered).split())
    text = html_to_text(payload.content.rendered)
    return AnnouncementRecord(
        id=payload.id,
        title=title,
        text=text,
        published=payload.date.date(),
        modified=payload.modified.date(),
        url=short_link(payload.link, payload.id),
        title_words=frozenset(normalized_words(title)),
        body_words=frozenset(normalized_words(text)),
    )


def _get_json(url: str, params: dict[str, str | int]) -> object:
    headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
    with (
        httpx.Client(headers=headers, timeout=_REQUEST_TIMEOUT) as client,
        client.stream("GET", url, params=params) as response,
    ):
        response.raise_for_status()
        body = bytearray()
        for chunk in response.iter_bytes():
            body.extend(chunk)
            if len(body) > _RESPONSE_BYTE_LIMIT:
                raise _ResponseTooLargeError
    return json.loads(body)


def _get_records(url: str, params: dict[str, str | int]) -> list[AnnouncementRecord]:
    return [
        _to_record(payload)
        for payload in _PAYLOADS.validate_python(_get_json(url, params))
    ]


def _load_snapshot(url: str) -> tuple[AnnouncementRecord, ...]:
    records: list[AnnouncementRecord] = []
    for page in range(_SNAPSHOT_PAGES):
        page_records = _get_records(
            url,
            {"per_page": _PAGE_SIZE, "offset": page * _PAGE_SIZE, "_fields": _FIELDS},
        )
        records.extend(page_records)
        if len(page_records) < _PAGE_SIZE:
            break
    return tuple(records)


def _snapshot_file(url: str, directory: str) -> Path | None:
    if not directory:
        return None
    return Path(directory) / f"{urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]}.json"


def _save_snapshot(
    path: Path, records: tuple[AnnouncementRecord, ...], fetched_at: datetime
) -> None:
    rows = [
        {
            "id": record.id,
            "modified": record.modified.isoformat(),
            "published": record.published.isoformat(),
            "text": record.text,
            "title": record.title,
            "url": record.url,
        }
        for record in records
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_suffix(".tmp")
    partial.write_text(
        json.dumps({"fetched_at": fetched_at.isoformat(), "records": rows}),
        encoding="utf-8",
    )
    partial.replace(path)


def _read_snapshot(path: Path) -> tuple[tuple[AnnouncementRecord, ...], datetime]:
    saved = json.loads(path.read_text(encoding="utf-8"))
    records = tuple(
        AnnouncementRecord(
            id=row["id"],
            title=row["title"],
            text=row["text"],
            published=date.fromisoformat(row["published"]),
            modified=date.fromisoformat(row["modified"]),
            url=row["url"],
            title_words=frozenset(normalized_words(row["title"])),
            body_words=frozenset(normalized_words(row["text"])),
        )
        for row in saved["records"]
    )
    return records, datetime.fromisoformat(saved["fetched_at"])


class AnnouncementSnapshotCache:
    def __init__(
        self,
        ttl: float = _SNAPSHOT_TTL,
        retry_delay: float = _RETRY_DELAY,
        *,
        background: bool = True,
        url: str | None = None,
        snapshot_dir: str | None = None,
    ) -> None:
        self._url = url or _settings.FINKI_ANNOUNCEMENTS_API_URL
        # The last good snapshot on disk, served when FINKI is down after a restart.
        self._file = _snapshot_file(
            self._url,
            _settings.SNAPSHOT_DIR if snapshot_dir is None else snapshot_dir,
        )
        self._ttl = ttl
        self._retry_delay = retry_delay
        self._background = background
        self._lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        self._records: tuple[AnnouncementRecord, ...] | None = None
        self._fetched_at = datetime.min.replace(tzinfo=UTC)
        # Never refreshed: monotonic time counts from boot, so a 0.0 start would
        # hold the first load back until the host has been up for a whole TTL.
        self._timestamp = -math.inf
        self._retry_after = 0.0
        self._failed = False

    def get(self) -> AnnouncementSnapshot:
        with self._lock:
            cached = self._records is not None
            due = self._refresh_due()
        if not cached:
            return self._load_cold()
        # Serve the cached copy right away; a slow upstream only delays the refresh.
        if due and self._refresh_lock.acquire(blocking=False):
            if self._background:
                threading.Thread(target=self._refresh_and_release, daemon=True).start()
            else:
                self._refresh_and_release()
        return self._snapshot()

    def _refresh_due(self) -> bool:
        now = time.monotonic()
        return now - self._timestamp >= self._ttl and now >= self._retry_after

    def _load_cold(self) -> AnnouncementSnapshot:
        with self._refresh_lock:
            with self._lock:
                needs_load = self._records is None and self._refresh_due()
            if needs_load:
                self._refresh()
        return self._snapshot()

    def _refresh(self) -> None:
        try:
            records = _load_snapshot(self._url)
        except (httpx.HTTPError, ValueError) as error:
            logger.warning("Failed to refresh announcements: %s", error)
            saved = self._read_saved()
            with self._lock:
                # Back off so a failing upstream is not hit on every call.
                self._retry_after = time.monotonic() + self._retry_delay
                self._failed = True
                if self._records is None and saved is not None:
                    self._records, self._fetched_at = saved
            return
        fetched_at = datetime.now(UTC)
        with self._lock:
            self._records = records
            self._fetched_at = fetched_at
            self._timestamp = time.monotonic()
            self._failed = False
        logger.info("Refreshed announcements snapshot")
        if self._file is not None:
            try:
                _save_snapshot(self._file, records, fetched_at)
            except OSError as error:
                logger.warning("Failed to save %s: %s", self._file, error)

    def _read_saved(
        self,
    ) -> tuple[tuple[AnnouncementRecord, ...], datetime] | None:
        if self._file is None or not self._file.exists():
            return None
        try:
            return _read_snapshot(self._file)
        except (OSError, ValueError, KeyError, TypeError) as error:
            logger.warning("Failed to read %s: %s", self._file, error)
            return None

    def _refresh_and_release(self) -> None:
        try:
            self._refresh()
        finally:
            self._refresh_lock.release()

    def _snapshot(self) -> AnnouncementSnapshot:
        with self._lock:
            if self._records is None:
                raise AnnouncementsUnavailableError
            return AnnouncementSnapshot(
                self._records, self._fetched_at, stale=self._failed
            )


_snapshot_cache = AnnouncementSnapshotCache()
# The events and job posts, each cached like the announcements.
_board_caches: dict[Board, AnnouncementSnapshotCache] = {}
_board_caches_lock = threading.Lock()


def get_announcement_snapshot(
    board: Board = Board.ANNOUNCEMENTS,
) -> AnnouncementSnapshot:
    """
    Return the newest posts of a board, refreshed every 15 minutes. A failed
    refresh serves the previous snapshot marked as stale.
    """
    if board is Board.ANNOUNCEMENTS:
        return _snapshot_cache.get()
    with _board_caches_lock:
        cache = _board_caches.setdefault(
            board, AnnouncementSnapshotCache(url=board_url(board))
        )
    return cache.get()


def search_remote_announcements(
    query: str, after: date, limit: int, board: Board = Board.ANNOUNCEMENTS
) -> list[AnnouncementRecord]:
    """
    Search older posts of a board with the WordPress full-text search, which
    is only reliable for Cyrillic queries.
    """
    try:
        return _get_records(
            board_url(board),
            {
                "search": query,
                "after": f"{after.isoformat()}T00:00:00",
                "per_page": limit,
                "_fields": _FIELDS,
            },
        )
    except (httpx.HTTPError, ValueError) as error:
        raise AnnouncementsUnavailableError from error


def fetch_announcement(
    id: int, board: Board = Board.ANNOUNCEMENTS
) -> AnnouncementRecord | None:
    url = f"{board_url(board).rstrip('/')}/{id}"
    try:
        payload = _get_json(url, {"_fields": _FIELDS})
        return _to_record(AnnouncementPayload.model_validate(payload))
    except httpx.HTTPStatusError as error:
        if error.response.status_code == httpx.codes.NOT_FOUND:
            return None
        raise AnnouncementsUnavailableError from error
    except (httpx.HTTPError, ValueError) as error:
        raise AnnouncementsUnavailableError from error
