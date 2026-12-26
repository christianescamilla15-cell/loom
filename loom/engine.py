"""Moves processes forward, one step at a time, and writes down every move in the same transaction that makes it.

Nothing is kept in memory between two calls. If the program dies on any line, whoever comes next finds in the
database what was done, what wasn't, and what nobody can know without looking outside.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Iterable

from loom.flow import Flow, Job, digest, written
from loom.store import Ask, Row, Store

LONGEST_WAIT = 300.0


class Refused(Exception):
    """What was asked can't be done. It says why, and nothing changed."""


class Engine:
    def __init__(self, store: Store, flows: Iterable[Flow]) -> None:
        self.store = store
        self.flows = {(f.name, f.version): f for f in flows}
        self.newest = {f.name: f for f in sorted(self.flows.values(), key=lambda f: f.version)}

    def create(self) -> None:
        """Makes the tables, if they aren't there, and signs up each version of each flow."""
        self.store.create()
        with self.store.tx() as ask:
            for (name, version), flow in self.flows.items():
                ask("insert into flow values (?, ?, ?) on conflict do nothing", name, version, flow.shape())
                if ask("select shape from flow where name = ? and version = ?", name, version)[0]["shape"] != flow.shape():
                    raise Refused(f"{name} {version} already exists with other steps: give this one a new version")

    # --- What a program asks for

    def start(self, flow: str, key: str, input: object, *, who: str, budget: int | None = None) -> str:
        """Starts a process, once. The key says which one it is: asking twice for the same gives back the first."""
        plan = self.newest[flow]
        if budget is None and any(s.cost for s in plan.steps.values()):
            raise Refused(f"{flow} has steps that cost money: say how much it may spend")
        with self.store.tx() as ask:
            run, now = uuid.uuid4().hex, self.store.now(ask)
            new = ask(
                "insert into run (id, flow, version, key, input, who, state, budget, at) values (?, ?, ?, ?, ?, ?, 'running', ?, ?) "
                "on conflict (flow, key) do nothing returning id",
                *(run, flow, plan.version, key, written(input), who, budget, now),
            )
            if not new:
                old = ask("select id, input from run where flow = ? and key = ?", flow, key)[0]
                if old["input"] != written(input):
                    raise Refused(f"{key} already started, with other data")
                return str(old["id"])
            for name in plan.steps:
                ask("insert into step (run, name, state) values (?, ?, 'pending')", run, name)
            self._note(ask, run, None, "started", who)
            self._open(ask, run, plan)
        return run

    # --- What a worker asks for

    def take(self, who: str) -> Job | None:
        """The next step that can be done now, or nothing. It belongs to whoever takes it until its time runs out."""
        mine = ", ".join(["(?, ?)"] * len(self.flows))
        while True:
            with self.store.tx() as ask:
                now = self.store.now(ask)
                found = ask(
                    "select run.id, step.name from step join run on run.id = step.run where step.due <= ? "
                    f"and (run.state = 'running' or step.state = 'running') and (run.flow, run.version) in (values {mine}) "
                    f"order by step.due limit 1{self.store.skip}",
                    *(now, *(part for flow in self.flows for part in flow)),
                )
                if not found:
                    return None
                run, step = self._lock(ask, found[0]["id"], found[0]["name"])
                # Between looking and locking, somebody else may have moved it.
                if step["due"] is not None and step["due"] <= now and (job := self._move(ask, run, step, who, now)):
                    return job

    def finish(self, job: Job, output: object) -> bool:
        """Keeps what the step returned, and opens the ones that waited for it. False: it was too late to count."""
        text = written(output)
        with self.store.tx() as ask:
            run, step = self._lock(ask, job.run, job.step.name)
            if not self._still(ask, job, step):
                return False
            self._charge(ask, run, step, job.step.cost if job.cost is None else job.cost)
            if job.step.answer is not None:
                due = self.store.now(ask) + job.step.answer
                self._set(ask, step, "asking", due=due, output=text)
                self._note(ask, job.run, job.step.name, "asked", None, digest(output))
            else:
                self._done(ask, run, step, text, "done", None)
            return True

    def fail(self, job: Job, why: BaseException, *, sure: bool = False, again: bool = True) -> None:
        """Sure: nothing happened outside. Without that, a step that can't be undone is left for a person to look at."""
        with self.store.tx() as ask:
            run, step = self._lock(ask, job.run, job.step.name)
            if self._still(ask, job, step):
                said = f"{type(why).__name__}: {why}"[:500]
                if job.step.once and not sure:
                    self._doubt(ask, run, step, said)
                else:
                    self._charge(ask, run, step, job.step.cost if job.cost is None else max(job.cost, job.step.cost))
                    self._again(ask, run, step, said, last=not again)

    # --- What only a person can say

    def waiting(self) -> list[Row]:
        """Everything that is stopped until a person says something."""
        with self.store.tx() as ask:
            rows = ask(
                "select run.id as run, run.flow, run.key, run.who, run.spent, run.budget, step.name as step, step.state, step.due, "
                "step.output, step.why from step join run on run.id = step.run "
                "where step.state = 'unknown' or (step.state in ('asking', 'held') and run.state = 'running') order by run.at, step.name"
            )
        for row in rows:
            row["shown"] = json.loads(row.pop("output") or "null")
            row["seen"] = digest(row["shown"])
        return rows

    def decide(self, run: str, step: str, *, who: str, yes: bool, seen: str, note: str = "") -> None:
        """A yes is worth something only for what that person saw: `seen` is the mark that `waiting` gave with it."""
        with self.store.tx() as ask:
            its_run, its_step = self._expect(ask, run, step, "asking")
            if its_run["state"] != "running":
                raise Refused(f"the process is already {its_run['state']}")
            if its_run["who"] == who:
                raise Refused(f"{who} started it, so somebody else has to answer")
            if digest(json.loads(its_step["output"])) != seen:
                raise Refused("what is being asked changed: look at it again")
            if its_step["due"] <= self.store.now(ask):
                raise Refused("the time to answer ran out")
            if yes:
                self._done(ask, its_run, its_step, its_step["output"], "yes", who, note)
            else:
                self._set(ask, its_step, "failed", why=f"{who} said no. {note}".strip())
                self._note(ask, run, step, "no", who, note)
                self._end(ask, run, "rejected", f"{who} said no to {step}. {note}".strip())

    def resolve(self, run: str, step: str, *, who: str, happened: bool, output: object = None) -> None:
        """Somebody looked outside. If it did happen, `output` is what the step would have returned."""
        with self.store.tx() as ask:
            its_run, its_step = self._expect(ask, run, step, "unknown")
            if happened:
                self._done(ask, its_run, its_step, written(output), "it happened", who)
            else:
                self._set(ask, its_step, "ready", due=self.store.now(ask))
                self._note(ask, run, step, "it didn't happen", who)

    def allow(self, run: str, *, who: str, budget: int) -> None:
        """More money for a process. What was stopped for lack of it goes on."""
        with self.store.tx() as ask:
            its = self._run(ask, run)
            if its["budget"] is None or budget <= its["budget"]:
                raise Refused("the new limit has to be higher than the one it has")
            ask("update run set budget = ? where id = ?", budget, run)
            self._note(ask, run, None, "allowed", who, str(budget))
            now = self.store.now(ask)
            ask("update step set state = 'ready', due = ?, why = null where run = ? and state = 'held'", now, run)

    def again(self, run: str, *, who: str) -> None:
        """Takes up a failed process where it failed, once what was wrong is fixed. What was done stays done."""
        with self.store.tx() as ask:
            its = self._run(ask, run)
            if its["state"] != "failed":
                raise Refused(f"only a failed process is taken up again, and this one is {its['state']}")
            ask("update run set state = 'running', why = null where id = ?", run)
            now = self.store.now(ask)
            again = "update step set state = 'ready', due = ?, strikes = 0, why = null where run = ? and state in ('failed', 'asking')"
            ask(again, now, run)  # What was being asked is asked again: its time to answer kept running meanwhile.
            self._note(ask, run, None, "again", who)

    def cancel(self, run: str, *, who: str, why: str = "") -> None:
        """Nothing else starts. What somebody is doing right now can't be called back, and its result is kept."""
        with self.store.tx() as ask:
            its = self._run(ask, run)
            if its["state"] not in ("running", "failed"):
                raise Refused(f"it is already {its['state']}")
            self._end(ask, run, "cancelled", f"{who} cancelled it. {why}".strip(), who)

    def look(self, run: str) -> Row:
        """The whole process: how it is, step by step, and everything that has happened to it."""
        with self.store.tx() as ask:
            found = ask("select * from run where id = ?", run)
            if not found:
                raise Refused(f"there is no process {run}")
            steps = ask("select name, state, attempt, due, output, why from step where run = ?", run)
            events = ask("select step, what, who, detail, at from event where run = ? order by id", run)
        for step in steps:
            step["output"] = json.loads(step["output"] or "null")
        return {**found[0], "input": json.loads(found[0]["input"]), "steps": {s["name"]: s for s in steps}, "events": events}

    # --- Moves. All of them inside somebody's transaction, and with the run locked.

    def _run(self, ask: Ask, run: str) -> Row:
        found = ask(f"select * from run where id = ?{self.store.lock}", run)
        if not found:
            raise Refused(f"there is no process {run}")
        return found[0]

    def _lock(self, ask: Ask, run: str, step: str) -> tuple[Row, Row]:
        its = self._run(ask, run)
        found = ask("select * from step where run = ? and name = ?", run, step)
        if not found:
            raise Refused(f"there is no step {step}")
        return its, found[0]

    def _expect(self, ask: Ask, run: str, step: str, state: str) -> tuple[Row, Row]:
        its_run, its_step = self._lock(ask, run, step)
        if its_step["state"] != state:
            raise Refused(f"{step} isn't {state}: it is {its_step['state']}")
        return its_run, its_step

    def _move(self, ask: Ask, run: Row, step: Row, who: str, now: float) -> Job | None:
        """Its time came: to start it, or to stop waiting for whoever had it."""
        flow = self.flows[run["flow"], run["version"]]
        plan = flow.steps[step["name"]]
        if step["state"] == "asking":
            self._set(ask, step, "failed", why="nobody answered in time")
            self._note(ask, run["id"], step["name"], "nobody answered", None)
            self._end(ask, run["id"], "failed", f"nobody answered {step['name']} in time")
        elif step["state"] == "running":
            silent = f"whoever was doing it went silent for {plan.within:g} s"
            if plan.once:
                self._doubt(ask, run, step, silent)
            else:
                self._charge(ask, run, step, plan.cost)
                self._again(ask, run, step, silent)
        elif run["budget"] is not None and run["spent"] + plan.cost > run["budget"]:
            why = f"it can cost {plan.cost} and there are {run['budget'] - run['spent']} left, in millionths"
            self._set(ask, step, "held", why=why)
            self._note(ask, run["id"], step["name"], "held", None, why)
        else:
            # The money and the try are counted before starting: if the program dies, they were already counted.
            ask("update run set spent = spent + ? where id = ?", plan.cost, run["id"])
            ask(
                "update step set state = 'running', attempt = attempt + 1, held = ?, due = ? where run = ? and name = ?",
                *(plan.cost, now + plan.within, run["id"], step["name"]),
            )
            self._note(ask, run["id"], step["name"], "taken", who, f"try {step['attempt'] + 1}")
            done = {s["name"]: s["output"] for s in ask("select name, output from step where run = ? and state = 'done'", run["id"])}
            before = {name: json.loads(done[name]) for name in flow.before(plan.name)}
            return Job(run["id"], plan, step["attempt"] + 1, json.loads(run["input"]), before)
        return None

    def _still(self, ask: Ask, job: Job, step: Row) -> bool:
        """Is this try the one that counts? One that arrives late may still end a doubt, but never change what was settled."""
        if step["attempt"] == job.attempt and step["state"] in ("running", "unknown"):
            return True
        self._note(ask, job.run, job.step.name, "too late", None, f"try {job.attempt}")
        return False

    def _charge(self, ask: Ask, run: Row, step: Row, cost: int) -> None:
        """Changes what was set aside for what it cost."""
        ask("update run set spent = spent + ? where id = ?", cost - step["held"], run["id"])
        ask("update step set held = 0 where run = ? and name = ?", run["id"], step["name"])

    def _doubt(self, ask: Ask, run: Row, step: Row, why: str) -> None:
        self._set(ask, step, "unknown", why=why)
        self._note(ask, run["id"], step["name"], "unknown", None, why)

    def _again(self, ask: Ask, run: Row, step: Row, why: str, *, last: bool = False) -> None:
        strikes = step["strikes"] + 1
        ask("update step set strikes = ? where run = ? and name = ?", strikes, run["id"], step["name"])
        self._note(ask, run["id"], step["name"], "error", None, why)
        if last or strikes >= self.flows[run["flow"], run["version"]].steps[step["name"]].tries:
            self._set(ask, step, "failed", why=why)
            if run["state"] == "running":
                self._end(ask, run["id"], "failed", f"{step['name']}: {why}")
        else:
            self._set(ask, step, "ready", due=self.store.now(ask) + min(2.0 ** (strikes - 1), LONGEST_WAIT), why=why)

    def _done(self, ask: Ask, run: Row, step: Row, output: str, what: str, who: str | None, detail: str = "") -> None:
        self._set(ask, step, "done", output=output)
        self._note(ask, run["id"], step["name"], what, who, detail)
        self._open(ask, run["id"], self.flows[run["flow"], run["version"]])

    def _open(self, ask: Ask, run: str, flow: Flow) -> None:
        """Opens the steps that have nothing left to wait for. If none is left at all, the process is done."""
        states = {s["name"]: s["state"] for s in ask("select name, state from step where run = ?", run)}
        for name, state in states.items():
            if state == "pending" and all(states[a] == "done" for a in flow.steps[name].after):
                ask("update step set state = 'ready', due = ? where run = ? and name = ?", self.store.now(ask), run, name)
        if set(states.values()) <= {"done"} and ask("update run set state = 'done' where id = ? and state = 'running' returning id", run):
            self._note(ask, run, None, "done", None)

    def _set(self, ask: Ask, step: Row, state: str, *, due: float | None = None, output: str | None = None, why: str | None = None) -> None:
        """A step without `due` doesn't move by itself."""
        ask(
            "update step set state = ?, due = ?, output = ?, why = ? where run = ? and name = ?",
            *(state, due, output, why, step["run"], step["name"]),
        )

    def _end(self, ask: Ask, run: str, state: str, why: str, who: str | None = None) -> None:
        ask("update run set state = ?, why = ? where id = ?", state, why, run)
        self._note(ask, run, None, state, who, why)

    def _note(self, ask: Ask, run: str, step: str | None, what: str, who: str | None, detail: str = "") -> None:
        ask(
            "insert into event (run, step, what, who, detail, at) values (?, ?, ?, ?, ?, ?)",
            *(run, step, what, who, detail, self.store.now(ask)),
        )
