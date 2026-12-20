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
        if sql.startswith("set "):
            return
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

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *_: object) -> None:
        return None

    def cursor(self) -> _Cursor:
        return self._cursor


def _connect(
    monkeypatch: pytest.MonkeyPatch,
    rows: list[tuple] | None = None,
    error: Exception | None = None,
) -> _Cursor:
    cursor = _Cursor(rows or [], error)
    connection = _Connection(cursor)

    def connect(*_: object, **__: object) -> _Connection:
        if isinstance(error, psycopg.OperationalError) and not isinstance(
            error, psycopg.errors.QueryCanceled
        ):
            raise error
        return connection

    monkeypatch.setattr(tool.psycopg, "connect", connect)
    return cursor


def test_returns_columns_and_json_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    cursor = _connect(
        monkeypatch, [("Ана", Decimal("2.5")), ("Борис", date(2026, 1, 2))]
    )

    result = tool.query_data("SELECT staff, hours FROM teaching;")

    assert cursor.executed[-1] == "SELECT staff, hours FROM teaching"
    assert result.columns == ["staff", "hours"]
    assert result.rows == [["Ана", 2.5], ["Борис", "2026-01-02"]]
    assert result.truncated is None


def test_caps_the_rows(monkeypatch: pytest.MonkeyPatch) -> None:
    _connect(monkeypatch, [("x", 1)] * (tool.MAX_ROWS + 5))

    result = tool.query_data("SELECT 1")

    assert len(result.rows) == tool.MAX_ROWS
    assert result.truncated is True


def test_returns_the_database_error(monkeypatch: pytest.MonkeyPatch) -> None:
    error = psycopg.errors.UndefinedColumn()
    _connect(monkeypatch, error=error)

    result = tool.query_data("SELECT nope FROM staff")

    assert result.error
    assert result.rows == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (psycopg.errors.QueryCanceled(), "5 секунди"),
        (psycopg.OperationalError("host secret"), "не е достапна"),
    ],
)
def test_timeouts_and_outages(
    monkeypatch: pytest.MonkeyPatch, error: Exception, expected: str
) -> None:
    _connect(monkeypatch, error=error)

    result = tool.query_data("SELECT 1")

    assert result.error is not None
    assert expected in result.error
    assert "secret" not in result.error


@pytest.mark.parametrize(("url", "listed"), [("", False), ("postgresql://x", True)])
def test_the_tool_is_listed_only_with_a_database(url: str, listed: bool) -> None:
    app = make_app(Settings(ASK_DATABASE_URL=url))

    names = {t.name for t in anyio.run(app.list_tools)}

    assert ("query_data" in names) is listed
