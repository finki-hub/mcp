import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import pytest

from app.utils import http_client


def _cache() -> http_client._JsonCache[dict]:
    return http_client._JsonCache[dict](  # noqa: SLF001
        "items/staff?limit=-1", base_url="https://directus.test"
    )


def _up(_url: str, **_kwargs: object) -> httpx.Response:
    return httpx.Response(
        200, json={"data": [{"name": "Ана"}]}, request=httpx.Request("GET", _url)
    )


def _down(_url: str, **_kwargs: object) -> httpx.Response:
    raise httpx.ConnectError("Directus is down")


def test_a_restart_during_an_outage_serves_the_saved_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(http_client._settings, "SNAPSHOT_DIR", str(tmp_path))  # noqa: SLF001
    monkeypatch.setattr(http_client.httpx, "get", _up)
    assert _cache().get() == {"data": [{"name": "Ана"}]}

    monkeypatch.setattr(http_client.httpx, "get", _down)
    assert _cache().get() == {"data": [{"name": "Ана"}]}


def test_without_a_saved_copy_the_outage_is_raised(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(http_client._settings, "SNAPSHOT_DIR", str(tmp_path))  # noqa: SLF001
    monkeypatch.setattr(http_client.httpx, "get", _down)
    with pytest.raises(httpx.ConnectError):
        _cache().get()


def test_a_failed_refresh_waits_before_asking_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_client._settings, "SNAPSHOT_DIR", "")  # noqa: SLF001
    clock = [0.0]
    calls: list[str] = []
    monkeypatch.setattr(http_client.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(http_client.httpx, "get", _up)
    cache = _cache()
    cache.get()

    def down(url: str, **kwargs: object) -> httpx.Response:
        calls.append(url)
        return _down(url, **kwargs)

    monkeypatch.setattr(http_client.httpx, "get", down)
    clock[0] = http_client._CACHE_TTL + 1  # noqa: SLF001
    cache.get()
    cache.get()
    clock[0] += http_client._RETRY_DELAY  # noqa: SLF001
    cache.get()

    assert len(calls) == 2


def test_a_cache_with_its_own_ttl_refreshes_after_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(http_client._settings, "SNAPSHOT_DIR", "")  # noqa: SLF001
    clock = [0.0]
    calls: list[str] = []

    def up(url: str, **kwargs: object) -> httpx.Response:
        calls.append(url)
        return _up(url, **kwargs)

    monkeypatch.setattr(http_client.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(http_client.httpx, "get", up)
    cache = http_client._JsonCache[dict](  # noqa: SLF001
        "items/exams", base_url="https://directus.test", ttl=600
    )
    cache.get()
    clock[0] = 599
    cache.get()
    assert len(calls) == 1
    clock[0] = 600
    cache.get()
    assert len(calls) == 2


def test_requests_refreshing_at_once_do_not_share_a_partial_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(http_client._settings, "SNAPSHOT_DIR", str(tmp_path))  # noqa: SLF001
    both_written = threading.Barrier(2, timeout=10)
    write = Path.write_bytes

    def write_and_wait(path: Path, data: bytes) -> int:
        written = write(path, data)
        both_written.wait()
        return written

    replaced: list[Path] = []
    monkeypatch.setattr(Path, "write_bytes", write_and_wait)
    monkeypatch.setattr(Path, "replace", lambda path, _target: replaced.append(path))
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(_cache()._save, [b"{}", b"{}"]))  # noqa: SLF001
    assert len(set(replaced)) == 2
    assert not caplog.records
