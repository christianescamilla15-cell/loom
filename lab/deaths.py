"""Kills the same process at every point where it can die, and counts what happened outside.

Three ways of writing it: a script that starts over, a script that saves its progress, and Loom. The program dies with
`kill -9`, without a goodbye, before and after each thing it writes and each thing it asks of the world. Then it is
started again, an hour later, and has to finish.

    python -m lab.deaths    # one death at every point, and then every pair of them: lab/deaths.json, in about three minutes
"""

from __future__ import annotations

import json
import os
import signal
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from examples.invoice import World, invoice
from loom import Engine, Job, Postgres, SQLite, one
from loom.store import Ask

INPUT = {"file": "F-1041.pdf", "supplier": "Aceros del Norte"}
OUTSIDE = ("model", "payment", "email")
MEMORY = Path("/dev/shm")  # What a process wrote outlives the process there too, and it is much faster than a disk.
type Way = Callable[[Path, "Death", int], None]


class Death:
    """Counts the points where it could die, and dies at the one it was told."""

    def __init__(self, at: int) -> None:
        self.left = at

    def point(self) -> None:
        self.left -= 1
        if self.left == 0:
            os.kill(os.getpid(), signal.SIGKILL)


class Mortal(World):
    def __init__(self, path: str, death: Death) -> None:
        super().__init__(path)
        self.death = death

    def do(self, what: str, key: str, detail: str = "") -> None:
        self.death.point()
        super().do(what, "it", detail)  # The world doesn't look at the key: the worst bank there is.
        self.death.point()


def _by_hand(where: Path, death: Death, saves: bool) -> None:
    world, saved = Mortal(str(where / "world.db"), death), where / "saved.json"
    done: dict[str, Any] = json.loads(saved.read_text()) if saves and saved.exists() else {}
    for name, step in invoice(world).steps.items():
        if name not in done:
            done[name] = step.does(Job("it", step, 1, INPUT, done))
            if saves:
                death.point()
                (where / "new").write_text(json.dumps(done))
                (where / "new").replace(saved)
                death.point()


def script(where: Path, death: Death, start: int) -> None:
    _by_hand(where, death, saves=False)


def saving(where: Path, death: Death, start: int) -> None:
    _by_hand(where, death, saves=True)


def loom(where: Path, death: Death, start: int) -> None:
    """The person who answers looks at the bank before saying whether it was paid."""
    dsn = where / "dsn"
    store = Postgres(dsn.read_text()) if dsn.exists() else SQLite(str(where / "loom.db"))
    tx, now = store.tx, store.now

    @contextmanager
    def mortal() -> Iterator[Ask]:
        death.point()
        with tx() as ask:
            yield ask
            death.point()
        death.point()

    store.tx = mortal  # type: ignore[method-assign]
    ahead = [3600.0 * start]
    store.now = lambda ask: now(ask) + ahead[0]  # type: ignore[method-assign]
    world = Mortal(str(where / "world.db"), death)
    engine = Engine(store, [invoice(world)])
    engine.create()
    run = engine.start("invoice", "F-1041", INPUT, who="ana", budget=1_000_000)
    while engine.look(run)["state"] == "running":
        while one(engine, "worker"):
            pass
        ahead[0] += 1  # Nothing to do yet: the waits between tries go by without waiting for them.
        for row in engine.waiting():
            if row["state"] == "asking":
                engine.decide(run, row["step"], who="luis", yes=True, seen=row["seen"])
            else:
                what = {"pay": "payment", "tell": "email"}[row["step"]]
                world.do("looked", "it")
                engine.resolve(run, row["step"], who="luis", happened=world.times(what, "it") > 0, output={"paid": 48200})


def survive(way: Way, where: Path, deaths: tuple[int, ...]) -> tuple[bool, dict[str, int]]:
    """Dies at each of those points, one start after another, and then finishes. Did it get to die as many times?"""
    died = 0
    for start, at in enumerate((*deaths, 0)):
        child = os.fork()
        if child == 0:
            code = 1
            try:
                way(where, Death(at), start)
                code = 0
            finally:
                os._exit(code)
        _, status = os.waitpid(child, 0)
        if os.WIFSIGNALED(status):
            died += 1
        elif os.waitstatus_to_exitcode(status):
            raise RuntimeError(f"{way.__name__} {deaths}: it didn't end")
    world = World(str(where / "world.db"))
    times = {what: world.times(what, "it") for what in (*OUTSIDE, "looked")}
    world.db.close()
    return died == len(deaths), times


def every_death(way: Way, *, twice: bool = False, prepare: Callable[[Path], None] = lambda where: None) -> list[dict[str, int]]:
    def tried(deaths: tuple[int, ...]) -> tuple[bool, dict[str, int]]:
        with tempfile.TemporaryDirectory(dir=MEMORY if MEMORY.exists() else None) as folder:
            prepare(Path(folder))
            return survive(way, Path(folder), deaths)

    told, first = [], 1
    while (result := tried((first,)))[0]:
        if twice:
            second = 1
            while (pair := tried((first, second)))[0]:
                told.append(pair[1])
                second += 1
        else:
            told.append(result[1])
        first += 1
    return told


def summary(told: list[dict[str, int]]) -> dict[str, int]:
    return {
        "deaths": len(told),
        **{f"{what} twice": sum(t[what] > 1 for t in told) for what in OUTSIDE},
        **{f"{what} never": sum(t[what] == 0 for t in told) for what in OUTSIDE},
        "a person had to look": sum(t["looked"] > 0 for t in told),
    }


def everything() -> dict[str, dict[str, dict[str, int]]]:
    ways = (script, saving, loom)
    return {
        name: {way.__name__: summary(every_death(way, twice=twice)) for way in ways} for name, twice in (("one", False), ("pairs", True))
    }


if __name__ == "__main__":
    Path(__file__).with_suffix(".json").write_text(json.dumps(everything(), indent=2) + "\n")
