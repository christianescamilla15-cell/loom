"""What runs inside the page: the same invoice with the engine and with a script, in one program that dies all at once.

The page is the world: it keeps what was paid and what was sent, and also the disk, because a disk outlives its computer.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

from examples.invoice import World, invoice
from loom import Engine, Flow, Job, Refused, SQLite, usd
from loom.store import Ask

DISK = "loom.db"
INPUT = {"file": "F-1041.pdf", "supplier": "Aceros del Norte"}
type Tell = Callable[..., None]


class Page(World):
    def __init__(self, tell: Tell, lane: str) -> None:
        super().__init__(":memory:")
        self.tell, self.lane = tell, lane

    def do(self, what: str, key: str, detail: str = "") -> None:
        super().do(what, key, detail)
        self.tell("did", self.lane, what)


class Disk(SQLite):
    """After each transaction, what is on the disk is handed to the page."""

    def __init__(self, path: str, saved: Callable[[], None], ahead: float) -> None:
        super().__init__(path)
        self.saved, self.ahead = saved, ahead

    @contextmanager
    def tx(self) -> Iterator[Ask]:
        with super().tx() as ask:
            yield ask
        self.saved()

    def now(self, ask: Ask) -> float:
        return super().now(ask) + self.ahead


async def with_loom(engine: Engine, tell: Tell, pace: float) -> None:
    run = engine.start("invoice", "F-1041", INPUT, who="ana", budget=usd("0.10"))
    while True:
        tell("loom", json.dumps(engine.look(run)), json.dumps(engine.waiting()))
        if engine.look(run)["state"] != "running":
            return
        if job := engine.take("this page"):
            tell("doing", "loom", job.step.name)
            await asyncio.sleep(pace)
            tell("ran", "loom", job.step.name)
            output = job.step.does(job)
            await asyncio.sleep(pace)
            engine.finish(job, output)
        else:
            await asyncio.sleep(0.05)


async def with_a_script(flow: Flow, tell: Tell, pace: float, said: asyncio.Queue[bool]) -> None:
    done: dict[str, Any] = {}
    for name, step in flow.steps.items():
        tell("doing", "script", name)
        await asyncio.sleep(pace)
        tell("ran", "script", name)
        done[name] = step.does(Job("F-1041", step, 1, INPUT, done))
        await asyncio.sleep(pace)
        if step.answer is not None:
            tell("asking", "script", json.dumps(done[name]))
            if not await said.get():
                break
        tell("done", "script", name)
    tell("ended", "script")


class Stage:
    def __init__(self, tell: Tell, start: int, pace: float) -> None:
        self.tell, self.pace, self.said = tell, pace, asyncio.Queue[bool]()
        # Each start is an hour later: whoever was doing a step has been silent for long enough.
        self.engine = Engine(Disk(DISK, lambda: tell("disk"), 3600.0 * start), [invoice(Page(tell, "loom"))])
        self.engine.create()

    async def play(self, script_too: bool) -> None:
        both = [with_loom(self.engine, self.tell, self.pace)]
        if script_too:
            both.append(with_a_script(invoice(Page(self.tell, "script")), self.tell, self.pace, self.said))
        await asyncio.gather(*both)

    def answer(self, lane: str, run: str, step: str, yes: bool, seen: str) -> None:
        if lane == "script":
            self.said.put_nowait(yes)
            return
        try:
            if seen:
                self.engine.decide(run, step, who="luis", yes=yes, seen=seen)
            else:
                self.engine.resolve(run, step, who="luis", happened=yes, output={"paid": 48200} if step == "pay" else "sent")
        except Refused as no:
            self.tell("refused", str(no))
