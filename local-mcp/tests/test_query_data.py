from datetime import date
from decimal import Decimal
from types import SimpleNamespace

import anyio
import psycopg
import pytest

from app.main import make_app
from app.tools import query_data as tool
from app.utils.settings import Settings


class _Cursor:
    def __init__(self, rows: list[tuple], error: Exception | None) -> None:
        self.rows = rows
        self.error = error
        self.description: list[SimpleNamespace] | None = None
        self.executed: list[str] = []

    def __enter__(self) -> _Cursor:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, sql: str) -> None:
        self.executed.append(sql)
        if self.error is not None:
            raise self.error
        self.description = [
            SimpleNamespace(name="staff"),
            SimpleNamespace(name="hours"),
        ]

    def fetchmany(self, size: int) -> list[tuple]:
        return self.rows[:size]


class _Connection:
    def __init__(self, cursor: _Cursor) -> None:
        self._cursor = cursor
        self.read_only = False
        self.cursor_name: str | None = None

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def execute(self, _sql: str) -> None:
        return None

    def cursor(self, name: str) -> _Cursor:
        self.cursor_name = name
        return self._cursor


def _connect(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[tuple] | None = None,
    error: Exception | None = None,
    *,
    unreachable: bool = False,
) -> _Connection:
    connection = _Connection(_Cursor(rows or [], error))

    def connect(*_: object, **__: object) -> _Connection:
        if unreachable:
            raise psycopg.OperationalError("connection to host secret failed")
        return connection

    monkeypatch.setattr(tool.psycopg, "connect", connect)
    return connection


_URL = "postgresql://ask_reader@db/directus"


def test_returns_columns_and_json_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    connection = _connect(
        monkeypatch,
        [
            ("Ана", Decimal("2.5")),
            ("Борис", date(2026, 1, 2)),
            (["А1", "Б1"], float("nan")),
            ({"a": [1]}, b"\x01"),
        ],
    )

    result = tool.query_data("SELECT staff, hours FROM teaching;", _URL)

    assert connection.read_only is True
    assert connection.cursor_name is not None
    assert connection._cursor.executed == ["SELECT staff, hours FROM teaching"]  # noqa: SLF001
    assert result.columns == ["staff", "hours"]
    assert result.rows == [
        ["Ана", 2.5],
        ["Борис", "2026-01-02"],
        [["А1", "Б1"], None],
        [{"a": [1]}, "01"],
    ]
    assert result.truncated is None


def test_caps_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _connect(monkeypatch, [("x", 1)] * (tool.MAX_ROWS + 5))

    result = tool.query_data("SELECT 1", _URL)

    assert len(result.rows) == tool.MAX_ROWS
    assert result.truncated is True


def test_returns_the_database_error(monkeypatch: pytest.MonkeyPatch) -> None:
    error = psycopg.errors.UndefinedColumn()
    _connect(monkeypatch, error=error)

    result = tool.query_data("SELECT nope FROM staff", _URL)

    assert result.error
    assert result.rows == []


def test_a_slow_query_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    _connect(monkeypatch, error=psycopg.errors.QueryCanceled())

    result = tool.query_data("SELECT 1", _URL)

    assert result.error is not None
    assert f"{tool.TIMEOUT_SECONDS} секунди" in result.error


def test_an_unreachable_database_hides_the_details(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _connect(monkeypatch, unreachable=True)

    result = tool.query_data("SELECT 1", _URL)

    assert result.error == "Базата моментално не е достапна."


@pytest.mark.parametrize(("url", "listed"), [("", False), ("postgresql://x", True)])
def test_the_tool_is_listed_only_with_a_database(url: str, listed: bool) -> None:
    app = make_app(Settings(ASK_DATABASE_URL=url))

    names = {t.name for t in anyio.run(app.list_tools)}

    assert ("query_data" in names) is listed
