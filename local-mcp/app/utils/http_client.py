"""# noqa: SIZE_OK - frozen plan/F4 scope keeps legacy and streamed caches in this module."""

import hashlib
import json
import logging
import threading
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Final, Literal, Protocol

import anyio
import httpx
import ijson
from pydantic import ValidationError

from app.schemas.defense import Diploma, DiplomaPayload, MasterDefense, MasterPayload
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

_CACHE_TTL = 3600  # 1 hour in seconds
# The exams change during the day and are announced to students at once.
EXAMS_CACHE_TTL: Final = 600
_RETRY_DELAY: Final = 60
_STREAM_CHUNK_SIZE: Final = 65536
_STREAM_BYTE_LIMIT: Final = 16 * 1024 * 1024
_STREAM_ITEM_LIMIT: Final = 10_000
_STREAM_DEPTH_LIMIT: Final = 2
_STREAM_DEADLINE_SECONDS: Final = 30.0

_settings = Settings()


class _JsonCache[JsonDocument]:
    """
    Time-bounded in-memory cache for a single upstream JSON document. On a
    failed refresh, the stale cache is returned when available, and the next
    attempt waits a minute so an outage does not stall every call. With
    `SNAPSHOT_DIR` set, the last good document is also kept on disk, so a
    restart during an outage still has it.
    """

    def __init__(self, filename: str, base_url: str, *, ttl: int = _CACHE_TTL) -> None:
        self._ttl = ttl
        self._filename = filename
        self._base_url = base_url
        self._data: JsonDocument | None = None
        self._timestamp = 0.0

    def get(self) -> JsonDocument:
        now = time.monotonic()
        if self._data is not None and (now - self._timestamp) < self._ttl:
            return self._data

        url = f"{self._base_url.rstrip('/')}/{self._filename}"
        try:
            response = httpx.get(url, timeout=30)
            response.raise_for_status()
            self._data = response.json()
            self._timestamp = now
            logger.info("Refreshed %s", url)
            self._save(response.content)
        except Exception:
            logger.exception("Failed to fetch %s", url)
            if self._data is None:
                self._data = self._read_saved()
            if self._data is None:
                raise
            self._timestamp = now - self._ttl + _RETRY_DELAY

        return self._data

    def _snapshot_file(self) -> Path | None:
        directory = _settings.SNAPSHOT_DIR
        if not directory:
            return None
        key = hashlib.sha256(f"{self._base_url}|{self._filename}".encode()).hexdigest()
        return Path(directory) / "json" / f"{key}.json"

    def _save(self, body: bytes) -> None:
        path = self._snapshot_file()
        if path is None:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            # Its own per thread: two requests can refresh the same data at once.
            partial = path.with_suffix(f".{threading.get_ident()}.tmp")
            partial.write_bytes(body)
            partial.replace(path)
        except OSError:
            logger.warning("Could not save %s", self._filename, exc_info=True)

    def _read_saved(self) -> JsonDocument | None:
        path = self._snapshot_file()
        if path is None or not path.is_file():
            return None
        try:
            data: JsonDocument = json.loads(path.read_bytes())
        except OSError, ValueError:
            logger.warning("Could not read the saved %s", self._filename)
            return None
        logger.warning("Serving the saved copy of %s", self._filename)
        return data


type _JsonScalar = bool | int | float | Decimal | str | None
type _JsonValue = _JsonScalar | list[_JsonValue] | dict[str, _JsonValue]
type _DefenseDomain = Literal["diplomas", "masters"]
type _SafeRefreshIssue = tuple[tuple[str | int, ...], str]
type _SafeResourceIssue = Literal[
    "byte_limit", "content_encoding", "deadline", "depth_limit", "item_limit"
]


@dataclass(slots=True)  # MUTABLE_OK: CPython writes traceback metadata onto exceptions.
class DefenseSnapshotRefreshError(Exception):
    domain: _DefenseDomain
    ordinal: int
    issues: tuple[_SafeRefreshIssue, ...]

    def __str__(self) -> str:
        details = ",".join(
            f"{'.'.join(map(str, location)) or 'root'}:{code}"
            for location, code in self.issues
        )
        return f"{self.domain} refresh failed at item {self.ordinal}: {details}"


@dataclass(slots=True)  # MUTABLE_OK: CPython writes traceback metadata onto exceptions.
class _InvalidJsonRootError(ValueError):
    def __str__(self) -> str:
        return "invalid JSON array root"


@dataclass(slots=True)  # MUTABLE_OK: CPython writes traceback metadata onto exceptions.
class _ResourceLimitError(ValueError):
    issue: _SafeResourceIssue


@dataclass(frozen=True, slots=True)
class _StreamEndpoint[Record]:
    domain: _DefenseDomain
    url: str
    validate_item: Callable[[_JsonValue], Record]


class _ByteParser(Protocol):
    def send(self, chunk: bytes) -> None: ...

    def close(self) -> None: ...


class _AsyncByteResponse(Protocol):
    def aiter_bytes(self, *, chunk_size: int) -> AsyncIterator[bytes]: ...


class _TypedItemSink[Record]:
    __slots__ = ("endpoint", "records")

    def __init__(self, endpoint: _StreamEndpoint[Record]) -> None:
        self.endpoint = endpoint
        self.records: list[Record] = []

    @property
    def ordinal(self) -> int:
        return len(self.records)

    def send(self, item: _JsonValue) -> None:
        if self.ordinal >= _STREAM_ITEM_LIMIT:
            raise _ResourceLimitError("item_limit")
        self.records.append(self.endpoint.validate_item(item))


class _RootArrayValidator:
    __slots__ = ("_complete", "_depth", "_started")

    def __init__(self) -> None:
        self._started = False
        self._complete = False
        self._depth = 0

    def send(self, event: tuple[str, _JsonScalar]) -> None:
        event_name, _value = event
        if self._complete:
            raise _InvalidJsonRootError
        if not self._started:
            if event_name != "start_array":
                raise _InvalidJsonRootError
            self._started = True
            self._depth = 1
            return
        if event_name in {"start_array", "start_map"}:
            self._depth += 1
            if self._depth > _STREAM_DEPTH_LIMIT:
                raise _ResourceLimitError("depth_limit")
        elif event_name in {"end_array", "end_map"}:
            self._depth -= 1
            if self._depth == 0:
                if event_name != "end_array":
                    raise _InvalidJsonRootError
                self._complete = True

    def ensure_complete(self) -> None:
        if not self._complete or self._depth != 0:
            raise _InvalidJsonRootError


def _safe_validation_issues(error: ValidationError) -> tuple[_SafeRefreshIssue, ...]:
    return tuple(
        (tuple(detail["loc"]), detail["type"])
        for detail in error.errors(
            include_url=False, include_context=False, include_input=False
        )
    )


def _close_parsers(
    parsers: tuple[_ByteParser, _ByteParser],
) -> tuple[_SafeRefreshIssue, ...] | None:
    issues: tuple[_SafeRefreshIssue, ...] | None = None
    for parser in parsers:
        try:
            parser.close()
        except ValidationError as error:
            issues = issues or _safe_validation_issues(error)
        except _ResourceLimitError as error:
            issues = issues or (((), error.issue),)
        except ijson.JSONError, _InvalidJsonRootError:
            issues = issues or (((), "invalid_json"),)
    return issues


def _open_stream(
    client: httpx.AsyncClient, url: str
) -> AbstractAsyncContextManager[httpx.Response]:
    return client.stream("GET", url)


def _enforce_identity_encoding(response: httpx.Response) -> None:
    content_codings = (
        coding.strip().casefold()
        for coding in response.headers.get("Content-Encoding", "").split(",")
    )
    if any(coding and coding != "identity" for coding in content_codings):
        raise _ResourceLimitError("content_encoding")


def _enforce_stream_limits(total_bytes: int, deadline: float) -> None:
    if time.monotonic() > deadline:
        raise _ResourceLimitError("deadline")
    if total_bytes > _STREAM_BYTE_LIMIT:
        raise _ResourceLimitError("byte_limit")


async def _consume_response[Record](
    response: _AsyncByteResponse,
    sink: _TypedItemSink[Record],
    *,
    deadline: float,
) -> None:
    root_validator = _RootArrayValidator()
    item_parser: _ByteParser = ijson.items_coro(sink, "item", multiple_values=True)
    root_parser: _ByteParser = ijson.basic_parse_coro(
        root_validator, multiple_values=True
    )
    close_issues: tuple[_SafeRefreshIssue, ...] | None = None
    issues: tuple[_SafeRefreshIssue, ...] | None = None
    total_bytes = 0
    try:
        async for chunk in response.aiter_bytes(chunk_size=_STREAM_CHUNK_SIZE):
            total_bytes += len(chunk)
            _enforce_stream_limits(total_bytes, deadline)
            item_parser.send(chunk)
            root_parser.send(chunk)
    except _ResourceLimitError as error:
        issues = (((), error.issue),)
    finally:
        close_issues = _close_parsers((item_parser, root_parser))
    issues = issues or close_issues
    if issues is not None:
        raise DefenseSnapshotRefreshError(
            sink.endpoint.domain, sink.ordinal, issues
        ) from None
    root_validator.ensure_complete()


async def _load_snapshot_async[Record](
    endpoint: _StreamEndpoint[Record],
) -> list[Record]:
    sink = _TypedItemSink(endpoint)
    issues: tuple[_SafeRefreshIssue, ...] | None = None
    try:
        async with httpx.AsyncClient(
            headers={"Accept-Encoding": "identity"}, timeout=30
        ) as client:
            with anyio.fail_after(_STREAM_DEADLINE_SECONDS):
                async with _open_stream(client, endpoint.url) as response:
                    response.raise_for_status()
                    _enforce_identity_encoding(response)
                    await _consume_response(
                        response,
                        sink,
                        deadline=time.monotonic() + _STREAM_DEADLINE_SECONDS,
                    )
    except TimeoutError:
        issues = (((), "deadline"),)
    except ValidationError as error:
        issues = _safe_validation_issues(error)
    except httpx.HTTPStatusError as error:
        issues = (((), f"http_status_{error.response.status_code}"),)
    except httpx.HTTPError:
        issues = (((), "transport"),)
    except _ResourceLimitError as error:
        issues = (((), error.issue),)
    except ijson.JSONError, _InvalidJsonRootError:
        issues = (((), "invalid_json"),)
    if issues is not None:
        raise DefenseSnapshotRefreshError(
            endpoint.domain, sink.ordinal, issues
        ) from None
    return sink.records


def _load_snapshot[Record](endpoint: _StreamEndpoint[Record]) -> list[Record]:
    return anyio.run(_load_snapshot_async, endpoint)


class _StreamedDefenseCache[Record]:
    def __init__(self, endpoint: _StreamEndpoint[Record]) -> None:
        self._endpoint = endpoint
        self._data: list[Record] | None = None
        self._timestamp = 0.0
        self._refresh_lock = threading.Lock()
        self._refresh_generation = 0
        self._refresh_error: DefenseSnapshotRefreshError | None = None

    def get(self) -> list[Record]:
        generation = self._refresh_generation
        now = time.monotonic()
        if self._data is not None and (now - self._timestamp) < _CACHE_TTL:
            return self._data
        with self._refresh_lock:
            if generation != self._refresh_generation:
                if self._data is not None:
                    return self._data
                if self._refresh_error is not None:
                    raise self._refresh_error
            now = time.monotonic()
            if self._data is not None and (now - self._timestamp) < _CACHE_TTL:
                return self._data
            try:
                data = _load_snapshot(self._endpoint)
            except DefenseSnapshotRefreshError as error:
                self._refresh_error = error
                self._refresh_generation += 1
                logger.warning(
                    "Failed to refresh %s snapshot: %s",
                    self._endpoint.domain,
                    error,
                )
                if self._data is None:
                    raise
                return self._data
            self._data = data
            self._timestamp = now
            self._refresh_error = None
            self._refresh_generation += 1
            logger.info("Refreshed %s snapshot", self._endpoint.domain)
            return data


def _validate_diploma(item: _JsonValue) -> Diploma:
    return DiplomaPayload.model_validate(item).to_public(_settings.DIPLOMAS_API_URL)


def _validate_master(item: _JsonValue) -> MasterDefense:
    return MasterPayload.model_validate(item).to_public(_settings.MASTERS_API_URL)


_courses_cache = _JsonCache[list[dict]](
    "catalog/courses.json",
    base_url=_settings.DIRECTUS_URL,
)
# Each exam session's stable link, which Directus redirects to the
# session's current schedule file.
_exam_sessions_cache = _JsonCache[list[dict]](
    "exam-sessions",
    base_url=_settings.DIRECTUS_URL,
    ttl=EXAMS_CACHE_TTL,
)
_timetables_cache = _JsonCache[list[dict]](
    "timetables",
    base_url=_settings.TIMETABLES_API_URL,
)
_timetable_detail_caches: dict[str, _JsonCache[dict]] = {}
_payments_cache = _JsonCache[dict]("payments.json", base_url=_settings.PAYMENTS_URL)
_recordings_cache = _JsonCache[dict](
    "recordings.json", base_url=_settings.RECORDINGS_URL
)
_DEGREE_PROGRAM_FIELDS: Final = (
    "code",
    "name",
    "name_en",
    "cycle",
    "duration_years",
    "accreditation",
    "language",
    "url",
    "title",
    "title_en",
    "ects",
    "coordinator.name",
    "description",
    "rules",
    "curriculum_program.name",
)
# Only the programs of published accreditations: a first-cycle program whose
# curriculum column belongs to an unpublished generation (the 2013 one, kept
# in Directus for the record) is left out, as `courses.json` leaves out its
# courses. Programs without a curriculum column (second and third cycle) stay.
_DEGREE_PROGRAM_FILTER: Final = {
    "filter[_or][0][curriculum_program][_null]": "true",
    "filter[_or][1][curriculum_program][generation][published][_eq]": "true",
}
DEGREE_PROGRAMS_PATH: Final = "items/degree_programs?" + urllib.parse.urlencode(
    {
        "fields": ",".join(_DEGREE_PROGRAM_FIELDS),
        "limit": -1,
        "sort": "id",
        **_DEGREE_PROGRAM_FILTER,
    },
)
_degree_programs_cache = _JsonCache[dict[str, list[dict]]](
    DEGREE_PROGRAMS_PATH,
    base_url=_settings.DIRECTUS_URL,
)
_diplomas_cache = _StreamedDefenseCache(
    _StreamEndpoint("diplomas", _settings.DIPLOMAS_API_URL, _validate_diploma)
)
_masters_cache = _StreamedDefenseCache(
    _StreamEndpoint("masters", _settings.MASTERS_API_URL, _validate_master)
)


_STAFF_ITEM_PARAMS: Final[dict[str, str | int]] = {
    "fields": "name,active,title,position,email,cabinet,profile,courses,consultations",
    "limit": -1,
    "sort": "id",
}
_ROOM_ITEM_PARAMS: Final[dict[str, str | int]] = {
    "fields": "name,type,location,description,floor,capacity,mrbs",
    "limit": -1,
    "sort": "id",
}
_ANTO_ITEM_PARAMS: Final[dict[str, str | int]] = {
    "fields": "quote",
    "limit": -1,
    "sort": "id",
}


def get_courses() -> list[dict]:
    """
    Fetch courses from Directus, returning a cached copy if it is less than
    one hour old.
    """
    return _courses_cache.get()


def get_payments() -> dict:
    """The payment orders site's index: the fees with their accounts and pages."""
    index = _payments_cache.get()
    defaults = index.get("defaults")
    if (
        not isinstance(index.get("presets"), list)
        or not isinstance(defaults, dict)
        or not {"payeeName", "payeeAccount", "programme"} <= defaults.keys()
        or not index.get("url")
    ):
        msg = "payments.json is missing its presets, defaults or url"
        raise TypeError(msg)
    return index


def get_recordings() -> list[dict]:
    """The recordings site's index: each course page with its recording groups."""
    courses = _recordings_cache.get().get("courses")
    if not isinstance(courses, list):
        msg = "recordings.json has no course list"
        raise TypeError(msg)
    return courses


def get_staff() -> list[dict]:
    """
    Fetch staff from Directus, returning a cached copy if it is less than
    one hour old.
    """
    return get_directus_items("staff", _STAFF_ITEM_PARAMS)


def get_rooms() -> list[dict]:
    """
    Fetch rooms from Directus, returning a cached copy if it is less than
    one hour old.
    """
    return get_directus_items("rooms", _ROOM_ITEM_PARAMS)


def get_exam_sessions() -> dict[str, str]:
    """
    Fetch each exam session's stable link path on Directus, such as
    /exam-sessions/2025-2026-juni, returning a cached copy if it is less
    than ten minutes old.
    """
    return {row["name"]: row["link"] for row in _exam_sessions_cache.get()}


def get_anto_quotes() -> list[str]:
    """
    Fetch Anto quotes from Directus, returning a cached copy if it is less
    than one hour old.
    """
    return [
        row["quote"] for row in get_directus_items("anto_quotes", _ANTO_ITEM_PARAMS)
    ]


_directus_item_caches: dict[str, _JsonCache[dict[str, list[dict]]]] = {}


def get_directus_items(
    collection: str, params: dict[str, str | int], *, ttl: int = _CACHE_TTL
) -> list[dict]:
    """
    Read the items of a public Directus collection, returning a cached copy
    of the same query if it is less than `ttl` seconds old (an hour).
    """
    filename = f"items/{collection}?{urllib.parse.urlencode(sorted(params.items()))}"
    cache = _directus_item_caches.setdefault(
        filename,
        _JsonCache[dict[str, list[dict]]](
            filename, base_url=_settings.DIRECTUS_URL, ttl=ttl
        ),
    )
    return cache.get()["data"]


def get_degree_programs() -> list[dict]:
    """
    Fetch the degree programs from Directus, returning a cached copy if it is
    less than one hour old.
    """
    return _degree_programs_cache.get()["data"]


def get_timetables() -> list[dict]:
    """
    Fetch timetable summaries, returning a cached copy if it is less than one
    hour old.
    """
    return _timetables_cache.get()


def get_timetable_detail(id: str) -> dict:
    """
    Fetch a timetable by ID, returning a cached copy if it is less than one
    hour old.
    """
    timetable_id = id.strip()
    if not timetable_id:
        raise ValueError("Timetable ID is required")

    cache = _timetable_detail_caches.setdefault(
        timetable_id,
        _JsonCache[dict](
            f"timetables/{timetable_id}",
            base_url=_settings.TIMETABLES_API_URL,
        ),
    )
    return cache.get()


def get_diplomas() -> list[Diploma]:
    return _diplomas_cache.get()


def get_masters() -> list[MasterDefense]:
    return _masters_cache.get()
