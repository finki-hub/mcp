import logging
import threading
import time
from datetime import UTC, datetime, timedelta
from itertools import takewhile
from typing import Final
from zoneinfo import ZoneInfo

import httpx

from app.schemas.service_status import ServiceStatus, ServiceStatusList
from app.utils.settings import Settings

logger = logging.getLogger(__name__)

# Whether FINKI's services answer, from the public Uptime Kuma status page.
# It checks every minute, so an answer, or a failed read, is kept only that long.

_PAGE: Final = "finki"
_CACHE_TTL: Final = 60
_TIMEOUT: Final = 10
_ZONE: Final = ZoneInfo("Europe/Skopje")
# Older than this, Kuma itself has stopped checking.
_FRESH: Final = timedelta(minutes=10)
_DOWN: Final = 0
_UP: Final = 1
_MAINTENANCE: Final = 3
# On the page, but not services students use.
_INTERNAL: Final = frozenset({"Ollama", "Public API"})

_settings = Settings()
_lock = threading.Lock()
_cache: tuple[float, ServiceStatusList] | None = None


def _now() -> datetime:
    return datetime.now(UTC)


def _time(beat: dict) -> datetime:
    return datetime.fromisoformat(beat["time"]).replace(tzinfo=UTC)


def _written(moment: datetime) -> str:
    return f"{moment.astimezone(_ZONE):%d.%m.%Y %H:%M}"


def _down_note(beats: list[dict]) -> str:
    streak = list(
        takewhile(
            lambda beat: beat["status"] not in {_UP, _MAINTENANCE}, reversed(beats)
        )
    )
    since = _written(_time(streak[-1]))
    if len(streak) < len(beats):
        return f"не работи од {since}"
    # Kuma shows only the last checks, so it may have failed long before them.
    return f"не работи подолго време, барем од {since}"


def _up_note(beats: list[dict]) -> str | None:
    """When it came back, if it was down within the beats Kuma shows."""
    streak = list(takewhile(lambda beat: beat["status"] == _UP, reversed(beats)))
    earlier = beats[: len(beats) - len(streak)]
    if not earlier or earlier[-1]["status"] != _DOWN:
        return None
    return f"повторно работи од {_written(_time(streak[-1]))}"


def _build(page: dict, heartbeats: dict, page_url: str) -> ServiceStatusList:
    down: list[ServiceStatus] = []
    unknown: list[ServiceStatus] = []
    up: list[ServiceStatus] = []
    checked: list[datetime] = []
    for group in page["publicGroupList"]:
        for monitor in group["monitorList"]:
            if monitor["name"] in _INTERNAL:
                continue
            beats = heartbeats["heartbeatList"].get(str(monitor["id"])) or []
            service = ServiceStatus(
                name=monitor["name"], url=monitor.get("url"), note=None
            )
            if beats:
                checked.append(_time(beats[-1]))
            status = beats[-1]["status"] if beats else None
            if not beats or _now() - _time(beats[-1]) > _FRESH:
                unknown.append(service)
            elif status == _DOWN:
                service.note = _down_note(beats)
                down.append(service)
            elif status == _UP:
                service.note = _up_note(beats)
                up.append(service)
            else:
                unknown.append(service)
    return ServiceStatusList(
        checked_at=_written(max(checked)) if checked else None,
        down=down or None,
        unknown=unknown or None,
        up=up or None,
        error=None,
        url=page_url,
    )


def _get(url: str) -> dict:
    response = httpx.get(url, timeout=_TIMEOUT)
    response.raise_for_status()
    return response.json()


def list_service_status() -> ServiceStatusList:
    """Which of FINKI's services answer now, as Uptime Kuma sees them."""
    global _cache  # noqa: PLW0603
    base = _settings.STATUS_URL.rstrip("/")
    page_url = f"{base}/status/{_PAGE}"
    with _lock:
        if _cache is not None and time.monotonic() - _cache[0] < _CACHE_TTL:
            return _cache[1]
        try:
            result = _build(
                _get(f"{base}/api/status-page/{_PAGE}"),
                _get(f"{base}/api/status-page/heartbeat/{_PAGE}"),
                page_url,
            )
        except httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError:
            logger.warning("The status page could not be read", exc_info=True)
            result = ServiceStatusList(
                checked_at=None,
                down=None,
                unknown=None,
                up=None,
                error="Статусот на сервисите моментално не е достапен.",
                url=page_url,
            )
        _cache = (time.monotonic(), result)
        return result
