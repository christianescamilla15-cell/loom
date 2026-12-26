"""Where a process is remembered. One engine, two databases: a file to try it, and PostgreSQL for several workers."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from typing import TYPE_CHECKING, Any, Protocol

if TYPE_CHECKING:
    import psycopg

type Row = dict[str, Any]
type Ask = Callable[..., list[Row]]

SCHEMA = """
create table if not exists flow (name text, version integer, shape text not null, primary key (name, version));
create table if not exists run (
  id text primary key, flow text not null, version integer not null, key text not null, input text not null,
  who text not null, state text not null, why text, budget bigint, spent bigint not null default 0, at {real} not null,
  unique (flow, key));
create table if not exists step (
  run text not null references run (id), name text not null, state text not null, attempt integer not null default 0,
  strikes integer not null default 0, held bigint not null default 0, due {real}, output text, why text,
  primary key (run, name));
create index if not exists step_due on step (due) where due is not null;
create table if not exists event (
  id {serial}, run text not null references run (id), step text, what text not null, who text, detail text, at {real} not null);
create index if not exists event_run on event (run, id);
"""


class Store(Protocol):
    lock: str  # What makes the others wait for this run...
    skip: str  # ...or leave it to whoever already has it.

    def tx(self) -> AbstractContextManager[Ask]:
        """Everything asked in here is kept, or none of it."""

    def now(self, ask: Ask) -> float:
        """One clock for every worker."""

    def create(self) -> None:
        """The tables, if they aren't there."""


class SQLite:
    """`begin immediate` lets one writer in at a time, so there is nothing else to lock."""

    lock = skip = ""

    def __init__(self, path: str) -> None:
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.row_factory = lambda cursor, row: {c[0]: v for c, v in zip(cursor.description, row, strict=True)}
        self.db.execute("pragma foreign_keys = on")

    @contextmanager
    def tx(self) -> Iterator[Ask]:
        self.db.execute("begin immediate")
        try:
            yield lambda sql, *values: self.db.execute(sql, values).fetchall()
        except BaseException:
            self.db.execute("rollback")
            raise
        self.db.execute("commit")

    def now(self, ask: Ask) -> float:
        return time.time()

    def create(self) -> None:
        self.db.executescript(SCHEMA.format(real="real", serial="integer primary key autoincrement"))


class Postgres:
    lock = " for update of run"
    skip = " for update of run skip locked"

    def __init__(self, dsn: str) -> None:
        import psycopg
        from psycopg.rows import dict_row

        self.db: psycopg.Connection[Row] = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)

    @contextmanager
    def tx(self) -> Iterator[Ask]:
        def ask(sql: str, *values: object) -> list[Row]:
            cursor = self.db.execute(sql.replace("?", "%s").encode(), values)
            return cursor.fetchall() if cursor.description else []

        with self.db.transaction():
            yield ask

    def now(self, ask: Ask) -> float:
        """The clock of the database: two workers never agree on the time."""
        return float(ask("select extract(epoch from clock_timestamp())::float8 as now")[0]["now"])

    def create(self) -> None:
        with self.db.transaction():
            self.db.execute("select pg_advisory_xact_lock(hashtext('loom'))")  # Two starting at once don't trip over each other.
            schema = SCHEMA.format(real="double precision", serial="bigint generated always as identity primary key")
            self.db.execute(schema.encode())
