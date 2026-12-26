"""A supplier's invoice, from the file to the payment. The model's answer is recorded: trying this costs nothing.

loom --app examples.invoice:app create
loom --app examples.invoice:app start invoice F-1041 '{"file": "F-1041.pdf", "supplier": "Aceros del Norte"}' --budget 0.10
loom --app examples.invoice:app work --until-idle
loom --app examples.invoice:app waiting
"""

from __future__ import annotations

import os
import sqlite3
from typing import Any

from loom import Engine, Flow, Job, Postgres, SQLite, usd

DAY = 24 * 3600
READ = {"supplier": "Aceros del Norte", "total": 48200, "currency": "MXN"}  # What a model answered for this file.


class World:
    """Everything that isn't ours: the model, the bank, the mail. It does what it is asked as many times as it is asked."""

    def __init__(self, path: str) -> None:
        self.db = sqlite3.connect(path, isolation_level=None, timeout=30)
        self.db.execute("create table if not exists did (what text, key text, detail text)")

    def do(self, what: str, key: str, detail: str = "") -> None:
        self.db.execute("insert into did values (?, ?, ?)", (what, key, detail))

    def times(self, what: str, key: str) -> int:
        return int(self.db.execute("select count(*) from did where what = ? and key = ?", (what, key)).fetchone()[0])


def invoice(world: World) -> Flow:
    flow = Flow("invoice", version=1)

    @flow.step(cost=usd("0.03"))
    def read(job: Job) -> Any:
        world.do("model", job.key, job.input["file"])
        job.spent(usd("0.021"))
        return READ

    @flow.step()
    def agreed(job: Job) -> Any:
        """What was agreed with this supplier. It doesn't need the invoice, so both go at the same time."""
        return {"supplier": job.input["supplier"], "up_to": 50000}

    @flow.ask(after=(read, agreed), answer=3 * DAY)
    def approve(job: Job) -> Any:
        """What the person sees is what gets paid: the next step reads it from here, and not from the model."""
        bill, deal = job[read], job[agreed]
        return {
            "pay": bill["total"],
            "to": bill["supplier"],
            "as_agreed": bill["supplier"] == deal["supplier"] and bill["total"] <= deal["up_to"],
        }

    @flow.step(after=approve, once=True)
    def pay(job: Job) -> Any:
        order = job[approve]
        world.do("payment", job.key, f"{order['pay']} to {order['to']}")
        return {"paid": order["pay"]}

    @flow.step(after=pay, once=True)
    def tell(job: Job) -> Any:
        world.do("email", job.key, f"we paid you {job[pay]['paid']}")
        return "sent"

    return flow


def app() -> Engine:
    database = os.environ.get("LOOM_DB", "loom.db")
    return Engine(Postgres(database) if database.startswith("postgresql://") else SQLite(database), [invoice(World("world.db"))])
