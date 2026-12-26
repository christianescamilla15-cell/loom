"""The same engine from a terminal: to work, to see what is stopped, and to answer."""

from __future__ import annotations

import argparse
import getpass
import importlib
import json
import os
import signal
import socket
import sys
from datetime import UTC, datetime

from loom.engine import Engine, Refused
from loom.flow import usd
from loom.store import Row
from loom.worker import one, work


def main(arguments: list[str] | None = None) -> int:
    asked = _options().parse_args(arguments)
    sys.path.insert(0, os.getcwd())
    module, _, name = asked.app.partition(":")
    # Whoever types this command says which program is theirs, as with `python -m`. It never comes from a process or a database.
    found = importlib.import_module(module)  # nosemgrep: python.lang.security.audit.non-literal-import.non-literal-import
    engine: Engine = getattr(found, name or "app")()
    try:
        return int(asked.do(engine, asked) or 0)
    except Refused as no:
        print(f"No: {no}", file=sys.stderr)
        return 1


def _options() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(prog="loom", description=__doc__)
    options.add_argument("--app", default=os.environ.get("LOOM_APP"), required="LOOM_APP" not in os.environ, help="module:function")
    options.add_argument("--who", default=getpass.getuser(), help="who is asking; by default, the user of this machine")
    does = options.add_subparsers(required=True, metavar="what")

    def add(name: str, do: object, help: str, *names: str) -> argparse.ArgumentParser:
        it = does.add_parser(name, help=help)
        it.set_defaults(do=do)
        for argument in names:
            it.add_argument(argument)
        return it

    add("create", lambda e, a: e.create(), "makes the tables and signs up the flows")
    start = add("start", _start, "starts a process, once for each key", "flow", "key", "input")
    start.add_argument("--budget", type=usd, help="the most it may spend, in dollars")
    add("work", _work, "does the steps that can be done").add_argument("--until-idle", action="store_true")
    add("waiting", _waiting, "what is stopped until a person says something")
    add("look", _look, "everything that happened to one process", "run")
    for word, yes in (("yes", True), ("no", False)):
        answer = add(word, _decide(yes), f"says {word} to what is being asked", "run", "step", "seen")
        answer.add_argument("--note", default="")
    add("happened", _happened, "it did happen, and this is what it returned", "run", "step", "output")
    add("didnt", lambda e, a: e.resolve(a.run, a.step, who=a.who, happened=False), "it didn't happen: do it", "run", "step")
    add("allow", lambda e, a: e.allow(a.run, who=a.who, budget=usd(a.budget)), "raises what it may spend, in dollars", "run", "budget")
    add("again", lambda e, a: e.again(a.run, who=a.who), "takes up a failed process where it failed", "run")
    add("cancel", lambda e, a: e.cancel(a.run, who=a.who, why=a.why), "nothing else starts", "run").add_argument("--why", default="")
    return options


def _start(engine: Engine, asked: argparse.Namespace) -> None:
    print(engine.start(asked.flow, asked.key, json.loads(asked.input), who=asked.who, budget=asked.budget))


def _work(engine: Engine, asked: argparse.Namespace) -> None:
    who = f"{socket.gethostname()}/{os.getpid()}"
    if asked.until_idle:
        while one(engine, who):
            pass
        return
    stopped: list[int] = []
    for told in (signal.SIGTERM, signal.SIGINT):
        signal.signal(told, lambda number, frame: stopped.append(number))
    work(engine, who, stop=lambda: bool(stopped))


def _waiting(engine: Engine, asked: argparse.Namespace) -> None:
    how = {"asking": "yes or no?", "unknown": "did it happen?", "held": "more money?"}
    for row in engine.waiting():
        print(f"{row['flow']} {row['key']} · {row['step']} · {how[row['state']]}\n  run {row['run']} · started by {row['who']}")
        if row["state"] == "asking":
            print(f"  {json.dumps(row['shown'], ensure_ascii=False)}\n  seen {row['seen']} · until {_when(row['due'])}")
        else:
            print(f"  {row['why']}")


def _look(engine: Engine, asked: argparse.Namespace) -> None:
    its: Row = engine.look(asked.run)
    limit = "" if its["budget"] is None else f" of {its['budget'] / 1e6:.6f}"
    print(f"{its['flow']} {its['version']} · {its['key']} · {its['state']} · spent {its['spent'] / 1e6:.6f}{limit} USD")
    if its["why"]:
        print(f"  {its['why']}")
    for event in its["events"]:
        said = " · ".join(part for part in (event["step"], event["what"], event["who"], event["detail"]) if part)
        print(f"  {_when(event['at'])}  {said}")


def _decide(yes: bool) -> object:
    return lambda e, a: e.decide(a.run, a.step, who=a.who, yes=yes, seen=a.seen, note=a.note)


def _happened(engine: Engine, asked: argparse.Namespace) -> None:
    engine.resolve(asked.run, asked.step, who=asked.who, happened=True, output=json.loads(asked.output))


def _when(at: float) -> str:
    return f"{datetime.fromtimestamp(at, UTC):%Y-%m-%d %H:%M:%S}Z"
