"""The same tests on the two databases. PostgreSQL's only run where there is one: LOOM_PG says where."""

from __future__ import annotations

import os
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest

from loom import Engine, Flow, Job, Postgres, SQLite
from loom.store import Ask

PG = os.environ.get("LOOM_PG", "")


class Clock:
    """Hours pass without waiting for them."""

    ahead = 0.0


def with_clock(store: SQLite | Postgres, clock: Clock) -> SQLite | Postgres:
    real = store.now

    def now(ask: Ask) -> float:
        return real(ask) + clock.ahead

    store.now = now  # type: ignore[method-assign]
    return store


type Open = Callable[[], SQLite | Postgres]


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.skipif(not PG, reason="LOOM_PG isn't set"))])
def database(request: pytest.FixtureRequest, tmp_path: Path) -> Iterator[Open]:
    """A new, empty database, that can be opened as many times as wanted."""
    if request.param == "sqlite":
        yield lambda: SQLite(str(tmp_path / "loom.db"))
        return
    name = f"t{uuid.uuid4().hex[:12]}"
    owner = Postgres(PG)
    owner.db.execute(f"create schema {name}".encode())
    yield lambda: Postgres(f"{PG}{'&' if '?' in PG else '?'}options=-csearch_path%3D{name}")
    owner.db.execute(f"drop schema {name} cascade".encode())
    owner.db.close()


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def engine_for(database: Open, clock: Clock) -> Callable[..., Engine]:
    def make(*flows: Flow) -> Engine:
        engine = Engine(with_clock(database(), clock), flows)
        engine.create()
        return engine

    return make


def drain(engine: Engine, who: str = "w1") -> list[str]:
    """Does everything that can be done now, and says in what order."""
    done = []
    while job := engine.take(who):
        done.append(job.step.name)
        try:
            output = job.step.does(job)
        except Exception as error:
            engine.fail(job, error)
        else:
            engine.finish(job, output)
    return done


def nothing(job: Job) -> None:
    """A step that does nothing."""


def called(name: str) -> Callable[[Job], None]:
    """Another that does nothing, with that name."""

    def it(job: Job) -> None:
        """Its name is all that matters."""

    it.__name__ = name
    return it
