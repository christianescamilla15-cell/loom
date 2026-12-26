"""`kill -9` at every point where the program can die, and many workers dying at the same time."""

from __future__ import annotations

import os
import random
import signal
import time
from collections import Counter
from pathlib import Path

import pytest

from lab.deaths import every_death, loom, saving, script, summary
from loom import Engine, Flow, Job, Postgres, one
from tests.conftest import PG, Open


def check(told: list[dict[str, int]]) -> None:
    for times in told:
        assert (times["payment"], times["email"]) == (1, 1)
        assert times["model"] >= 1


def test_wherever_it_dies_it_pays_once_and_ends(tmp_path: Path) -> None:
    told = every_death(loom)
    check(told)
    assert len(told) > 60, "the points where it can die are being counted"
    assert max(t["model"] for t in told) == 2, "a repeatable step can be paid for once more, and no more than that"


@pytest.mark.skipif(not PG, reason="LOOM_PG isn't set")
def test_wherever_it_dies_in_postgres_too() -> None:
    schemas: list[str] = []

    def prepare(where: Path) -> None:
        schemas.append(f"d{len(schemas)}_{os.getpid()}")
        with Postgres(PG).db as db:
            db.execute(f"create schema {schemas[-1]}".encode())
        (where / "dsn").write_text(f"{PG}{'&' if '?' in PG else '?'}options=-csearch_path%3D{schemas[-1]}")

    check(every_death(loom, prepare=prepare))
    with Postgres(PG).db as db:
        for schema in schemas:
            db.execute(f"drop schema {schema} cascade".encode())


@pytest.mark.slow
def test_it_dies_and_the_one_that_comes_next_dies_too() -> None:
    told = every_death(loom, twice=True)
    check(told)
    assert len(told) > 2000


def test_the_other_two_ways_do_pay_twice() -> None:
    """If they didn't, the test above would prove nothing."""
    assert summary(every_death(script))["payment twice"] == 3
    assert summary(every_death(saving))["payment twice"] == 2


@pytest.mark.slow
@pytest.mark.skipif(not PG, reason="LOOM_PG isn't set")
@pytest.mark.parametrize("database", ["postgres"], indirect=True)
def test_many_workers_that_keep_dying_dont_repeat_nor_lose_anything(database: Open, tmp_path: Path) -> None:
    runs, workers = 150, 8
    owner = database()
    assert isinstance(owner, Postgres)
    owner.create()
    owner.db.execute("create table outside (key text, what text)")
    flow = Flow("f", 1)

    @flow.step(within=0.5, tries=1000)
    def think(job: Job) -> object:
        return job.input

    @flow.step(after=think, once=True, within=0.5)
    def pay(job: Job) -> object:
        db.db.execute("insert into outside values (%s, 'pay')", (job.key,))
        return job[think]

    engine = Engine(owner, [flow])
    engine.create()
    for n in range(runs):
        engine.start("f", str(n), n, who="ana")

    children: set[int] = set()
    ended = 0
    dice = random.Random(7)
    deadline = time.monotonic() + 90
    while ended < runs and time.monotonic() < deadline:
        while len(children) < workers:
            if (child := os.fork()) == 0:
                db = database()
                assert isinstance(db, Postgres)
                mine = Engine(db, [flow])
                while True:
                    if not one(mine, f"w{os.getpid()}"):
                        time.sleep(0.02)
            children.add(child)
        time.sleep(0.05)
        victim = dice.choice(sorted(children))
        os.kill(victim, signal.SIGKILL)
        os.waitpid(victim, 0)
        children.discard(victim)
        for row in engine.waiting():
            paid = owner.db.execute("select 1 from outside where key = %s", (f"{row['run']}/pay",)).fetchone()
            engine.resolve(row["run"], row["step"], who="luis", happened=paid is not None, output=int(row["key"]))
        ended = owner.db.execute("select count(*) as n from run where state = 'done'").fetchone()["n"]  # type: ignore[index]
    for child in children:
        os.kill(child, signal.SIGKILL)
        os.waitpid(child, 0)
    assert ended == runs
    paid_times = Counter(row["key"] for row in owner.db.execute("select key from outside").fetchall())
    assert len(paid_times) == runs
    assert set(paid_times.values()) == {1}
    outputs = owner.db.execute("select r.input, s.output from run r join step s on s.run = r.id where s.name = 'pay'").fetchall()
    assert all(row["input"] == row["output"] for row in outputs)
