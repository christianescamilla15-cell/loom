"""Each promise, and what happens to whoever tries to break it."""

from __future__ import annotations

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import Any

import psycopg
import pytest

from loom import Engine, Flow, Job, NotDone, Postgres, Refused, one, usd
from loom.store import Ask, Row
from tests.conftest import Clock, Open, called, drain, nothing

type Make = Callable[..., Engine]
DAY = 86400.0


def flow_of(does: Callable[[Job], object] = nothing, name: str = "f", version: int = 1, **how: Any) -> Flow:
    flow = Flow(name, version)
    flow.step(**how)(does)
    return flow


def state(engine: Engine, run: str) -> str:
    return str(engine.look(run)["state"])


def happened(engine: Engine, run: str) -> list[str]:
    return [e["what"] for e in engine.look(run)["events"]]


def asked(engine: Engine) -> Row:
    [row] = engine.waiting()
    return row


# --- Order


def test_a_step_waits_for_all_the_ones_before_it_and_gets_what_they_returned(engine_for: Make) -> None:
    flow = Flow("f", 1)

    @flow.step()
    def left(job: Job) -> object:
        return job.input["n"] + 1

    @flow.step()
    def right(job: Job) -> object:
        return job.input["n"] * 10

    @flow.step(after=(left, right))
    def both(job: Job) -> object:
        return [job[left], job["right"]]

    engine = engine_for(flow)
    run = engine.start("f", "k", {"n": 1}, who="ana")
    assert drain(engine)[-1] == "both"
    assert engine.look(run)["steps"]["both"]["output"] == [2, 10]
    assert state(engine, run) == "done"


def test_two_steps_that_dont_need_each_other_go_at_the_same_time(engine_for: Make) -> None:
    flow = Flow("f", 1)
    for name in ("left", "right"):
        flow.step()(called(name))
    engine = engine_for(flow)
    engine.start("f", "k", None, who="ana")
    taken = {job.step.name for who in ("w1", "w2") if (job := engine.take(who))}
    assert taken == {"left", "right"}
    assert engine.take("w3") is None


def test_a_step_only_sees_the_ones_that_are_surely_done_before_it(engine_for: Make) -> None:
    flow = Flow("f", 1)

    @flow.step()
    def one_side(job: Job) -> object:
        return 1

    @flow.step(tries=1)
    def other_side(job: Job) -> object:
        return job["one_side"]

    engine = engine_for(flow)
    run = engine.start("f", "k", None, who="ana")
    drain(engine)
    assert "KeyError" in engine.look(run)["why"]


def test_a_step_cant_wait_for_one_that_isnt_above_it_nor_have_the_name_of_another() -> None:
    flow = Flow("f", 1)
    with pytest.raises(ValueError, match="waits for later"):
        flow.step(after="later")(nothing)
    flow.step()(nothing)
    with pytest.raises(ValueError, match="two steps"):
        flow.step()(nothing)


# --- Starting


def test_asking_twice_for_the_same_process_starts_one(engine_for: Make) -> None:
    engine = engine_for(flow_of())
    first = engine.start("f", "F-1", {"n": 1}, who="ana")
    assert engine.start("f", "F-1", {"n": 1}, who="luis") == first
    with pytest.raises(Refused, match="other data"):
        engine.start("f", "F-1", {"n": 2}, who="ana")
    assert drain(engine) == ["nothing"]


def test_a_version_cant_change_its_steps_and_a_process_ends_with_the_one_it_began(engine_for: Make, database: Open) -> None:
    engine = engine_for(flow_of())
    run = engine.start("f", "k", None, who="ana")
    changed = flow_of(once=True)
    with pytest.raises(Refused, match="new version"):
        Engine(database(), [changed]).create()
    second = flow_of(lambda job: "new", version=2)
    only_new = Engine(database(), [second])
    only_new.create()
    assert only_new.take("w2") is None, "a worker without that version leaves it alone"
    assert Engine(database(), [flow_of(), second]).start("f", "k2", None, who="ana") != run
    assert (job := only_new.take("w2")) is not None
    assert job.step.name == "<lambda>"


# --- Several at once


def test_an_old_answer_about_what_comes_next_doesnt_give_a_step_twice(engine_for: Make, monkeypatch: pytest.MonkeyPatch) -> None:
    """In PostgreSQL, whoever waited for the lock may be holding what the table said before somebody else changed it."""
    engine = engine_for(flow_of(once=True))
    run = engine.start("f", "k", None, who="ana")
    job = engine.take("w1")
    assert job is not None
    tx, old = engine.store.tx, [{"id": run, "name": "nothing"}]

    @contextmanager
    def behind() -> Iterator[Ask]:
        with tx() as ask:
            yield lambda sql, *values: [old.pop()] if old and "step.due <=" in sql else ask(sql, *values)

    monkeypatch.setattr(engine.store, "tx", behind)
    assert engine.take("w2") is None
    assert engine.look(run)["steps"]["nothing"]["state"] == "running"


# --- Errors


def test_an_error_is_tried_again_each_time_later_until_the_tries_run_out(engine_for: Make, clock: Clock) -> None:
    def broken(job: Job) -> object:
        raise ConnectionError("no answer")

    engine = engine_for(flow_of(broken, tries=3))
    run = engine.start("f", "k", None, who="ana")
    for wait in (1, 2):
        assert drain(engine) == ["broken"]
        clock.ahead += wait - 0.5
        assert drain(engine) == [], "too soon"
        clock.ahead += 0.6
    assert drain(engine) == ["broken"]
    assert (state(engine, run), engine.look(run)["why"]) == ("failed", "broken: ConnectionError: no answer")


def test_what_was_wrong_is_fixed_and_it_goes_on_from_there_without_repeating(engine_for: Make) -> None:
    flow = Flow("f", 1)
    fixed: list[int] = []
    times: list[int] = []

    @flow.step()
    def dear(job: Job) -> object:
        times.append(1)
        return "x"

    @flow.step(after=dear, tries=1)
    def fragile(job: Job) -> object:
        if not fixed:
            raise RuntimeError("bad template")
        return job[dear]

    engine = engine_for(flow)
    run = engine.start("f", "k", None, who="ana")
    drain(engine)
    assert state(engine, run) == "failed"
    fixed.append(1)
    engine.again(run, who="luis")
    drain(engine)
    assert (state(engine, run), len(times)) == ("done", 1)
    with pytest.raises(Refused, match="only a failed"):
        engine.again(run, who="luis")


def test_a_step_that_cant_be_undone_is_only_repeated_if_it_surely_didnt_happen(engine_for: Make, clock: Clock) -> None:
    answers: list[Exception] = [NotDone("the bank was closed"), TimeoutError("no answer")]

    def pay(job: Job) -> object:
        raise answers.pop(0)

    engine = engine_for(flow_of(pay, once=True))
    run = engine.start("f", "k", None, who="ana")
    one(engine, "w1")
    assert engine.look(run)["steps"]["pay"]["state"] == "ready"
    clock.ahead += 10
    one(engine, "w1")
    clock.ahead += 30 * DAY
    assert engine.take("w1") is None, "with the doubt open nobody touches it, however long it takes"
    assert (asked(engine)["state"], asked(engine)["why"]) == ("unknown", "TimeoutError: no answer")


def test_sure_and_for_good_ends_the_process(engine_for: Make) -> None:
    def pay(job: Job) -> object:
        raise NotDone("that account doesn't exist", again=False)

    engine = engine_for(flow_of(pay, once=True))
    run = engine.start("f", "k", None, who="ana")
    one(engine, "w1")
    assert state(engine, run) == "failed"


def test_a_result_that_cant_be_written_down_doesnt_get_lost(engine_for: Make) -> None:
    engine = engine_for(flow_of(lambda job: object(), once=True))
    engine.start("f", "k", None, who="ana")
    one(engine, "w1")
    assert asked(engine)["state"] == "unknown"


# --- Whoever goes silent, and whoever comes back late


def test_a_repeatable_step_goes_to_somebody_else_and_the_late_one_doesnt_count(engine_for: Make, clock: Clock) -> None:
    engine = engine_for(flow_of(within=60))
    run = engine.start("f", "k", None, who="ana")
    slow = engine.take("w1")
    assert slow is not None
    assert engine.take("w2") is None
    clock.ahead += 61
    assert engine.take("w2") is None, "first it is given up for lost"
    clock.ahead += 2
    quick = engine.take("w2")
    assert quick is not None
    assert quick.key == slow.key
    assert not engine.finish(slow, "late")
    assert engine.finish(quick, "good")
    assert not engine.finish(quick, "twice")
    assert engine.look(run)["steps"]["nothing"]["output"] == "good"
    assert happened(engine, run).count("too late") == 2


def test_a_doubt_ends_when_whoever_was_doing_it_comes_back(engine_for: Make, clock: Clock) -> None:
    engine = engine_for(flow_of(once=True, within=60))
    run = engine.start("f", "k", None, who="ana")
    slow = engine.take("w1")
    clock.ahead += 61
    assert engine.take("w2") is None
    assert asked(engine)["state"] == "unknown"
    assert slow is not None
    assert engine.finish(slow, "paid")
    assert state(engine, run) == "done"


@pytest.mark.parametrize("once", [True, False])
def test_a_step_is_cut_when_its_time_runs_out_so_it_cant_happen_later(engine_for: Make, once: bool) -> None:
    after: list[str] = []

    def stubborn(job: Job) -> None:
        try:
            time.sleep(5)
        except Exception:
            after.append("went on")
        after.append("paid")

    engine = engine_for(flow_of(stubborn, once=once, within=0.05))
    run = engine.start("f", "k", None, who="ana")
    began = time.monotonic()
    one(engine, "w1")
    assert (time.monotonic() - began < 2, after) == (True, [])
    step = engine.look(run)["steps"]["stubborn"]
    assert (step["state"], step["why"]) == ("unknown" if once else "ready", "TimeUp: it took more than 0.05 s")
    time.sleep(0.1)  # And the alarm doesn't ring for anybody else.


@pytest.mark.parametrize("did", [True, False])
def test_a_person_ends_the_doubt_and_the_late_one_no_longer_counts(engine_for: Make, clock: Clock, did: bool) -> None:
    engine = engine_for(flow_of(once=True, within=60))
    run = engine.start("f", "k", None, who="ana")
    slow = engine.take("w1")
    assert slow is not None
    clock.ahead += 61
    engine.take("w2")
    engine.resolve(run, "nothing", who="luis", happened=did, output={"folio": 7})
    if did:
        assert engine.look(run)["steps"]["nothing"]["output"] == {"folio": 7}
        assert state(engine, run) == "done"
    else:
        assert not engine.finish(slow, "late")
        assert (again := engine.take("w2")) is not None
        assert again.attempt == 2
    assert not engine.finish(slow, "late")
    with pytest.raises(Refused, match="isn't unknown"):
        engine.resolve(run, "nothing", who="luis", happened=True)


# --- People


def approval(answer: float = 3 * DAY) -> Flow:
    flow = Flow("f", 1)
    flow.ask(answer=answer)(ask := _show)
    flow.step(after=ask, once=True)(pay)
    return flow


def _show(job: Job) -> object:
    return {"pay": job.input}


def pay(job: Job) -> object:
    return job["_show"]["pay"]


def test_what_is_done_is_what_that_person_saw(engine_for: Make) -> None:
    engine = engine_for(approval())
    run = engine.start("f", "k", 48200, who="ana")
    assert drain(engine) == ["_show"]
    row = asked(engine)
    assert row["shown"] == {"pay": 48200}
    with pytest.raises(Refused, match="somebody else"):
        engine.decide(run, "_show", who="ana", yes=True, seen=row["seen"])
    with pytest.raises(Refused, match="look at it again"):
        engine.decide(run, "_show", who="luis", yes=True, seen="another")
    assert engine.take("w1") is None
    engine.decide(run, "_show", who="luis", yes=True, seen=row["seen"])
    drain(engine)
    assert engine.look(run)["steps"]["pay"]["output"] == 48200
    with pytest.raises(Refused, match="isn't asking"):
        engine.decide(run, "_show", who="luis", yes=False, seen=row["seen"])


def test_a_no_ends_it_for_good(engine_for: Make) -> None:
    engine = engine_for(approval())
    run = engine.start("f", "k", 1, who="ana")
    drain(engine)
    engine.decide(run, "_show", who="luis", yes=False, seen=asked(engine)["seen"], note="wrong supplier")
    assert drain(engine) == []
    assert (state(engine, run), engine.look(run)["why"]) == ("rejected", "luis said no to _show. wrong supplier")
    with pytest.raises(Refused, match="only a failed"):
        engine.again(run, who="ana")


@pytest.mark.parametrize("somebody_looked", [True, False])
def test_silence_is_never_a_yes(engine_for: Make, clock: Clock, somebody_looked: bool) -> None:
    engine = engine_for(approval(answer=DAY))
    run = engine.start("f", "k", 1, who="ana")
    drain(engine)
    seen = asked(engine)["seen"]
    clock.ahead += DAY + 1
    if somebody_looked:
        assert drain(engine) == []
        assert state(engine, run) == "failed"
        engine.again(run, who="ana")
        assert drain(engine) == ["_show"], "and it can be asked again"
    else:
        with pytest.raises(Refused, match="ran out"):
            engine.decide(run, "_show", who="luis", yes=True, seen=seen)


# --- Money


def spender(cost: str, says: str | None = None, fails: int = 0) -> Flow:
    left = [fails]

    def think(job: Job) -> object:
        if says is not None:
            job.spent(usd(says))
        if left[0]:
            left[0] -= 1
            raise TimeoutError
        return "ok"

    return flow_of(think, cost=usd(cost))


def test_it_stops_before_spending_what_it_doesnt_have_and_goes_on_when_there_is_more(engine_for: Make) -> None:
    engine = engine_for(spender("0.05"))
    with pytest.raises(Refused, match="how much"):
        engine.start("f", "k", None, who="ana")
    run = engine.start("f", "k", None, who="ana", budget=usd("0.04"))
    assert drain(engine) == []
    assert asked(engine)["state"] == "held"
    with pytest.raises(Refused, match="higher"):
        engine.allow(run, who="luis", budget=usd("0.04"))
    engine.allow(run, who="luis", budget=usd("0.05"))
    assert drain(engine) == ["think"]
    assert state(engine, run) == "done"


def test_what_a_failed_try_could_have_cost_counts_as_spent(engine_for: Make, clock: Clock) -> None:
    engine = engine_for(spender("0.05", says="0.01", fails=1))
    run = engine.start("f", "k", None, who="ana", budget=usd(1))
    one(engine, "w1")
    assert engine.look(run)["spent"] == usd("0.05")
    clock.ahead += 5
    one(engine, "w1")
    assert engine.look(run)["spent"] == usd("0.06"), "and from the good one, what it said it cost"


def test_money_is_set_aside_before_starting_so_two_at_once_dont_overspend(engine_for: Make, clock: Clock) -> None:
    flow = Flow("f", 1)
    for name in ("left", "right"):
        flow.step(cost=usd("0.05"))(called(name))
    engine = engine_for(flow)
    run = engine.start("f", "k", None, who="ana", budget=usd("0.09"))
    assert engine.take("w1") is not None
    assert engine.take("w2") is None
    clock.ahead += 61
    engine.take("w2")
    assert engine.look(run)["spent"] == usd("0.05"), "whoever died may have spent it"


@pytest.mark.parametrize("amount", ["-1", "0.0000001"])
def test_an_amount_that_isnt_one(amount: str) -> None:
    with pytest.raises(ValueError, match="millionths"):
        usd(amount)


# --- Stopping it


def test_after_cancelling_nothing_starts_but_what_was_going_on_is_kept(engine_for: Make, clock: Clock) -> None:
    flow = flow_of(once=True)
    flow.step(after=nothing)(pay)
    engine = engine_for(flow)
    run = engine.start("f", "k", None, who="ana")
    job = engine.take("w1")
    assert job is not None
    engine.cancel(run, who="ana", why="duplicate")
    assert engine.finish(job, "paid")
    assert drain(engine) == []
    look = engine.look(run)
    assert (look["state"], look["steps"]["nothing"]["output"]) == ("cancelled", "paid")
    with pytest.raises(Refused, match="already cancelled"):
        engine.cancel(run, who="ana")


def test_a_doubt_is_told_even_in_a_cancelled_process(engine_for: Make, clock: Clock) -> None:
    engine = engine_for(flow_of(once=True))
    run = engine.start("f", "k", None, who="ana")
    engine.take("w1")
    engine.cancel(run, who="ana")
    clock.ahead += 61
    assert engine.take("w2") is None
    assert asked(engine)["state"] == "unknown"
    engine.resolve(run, "nothing", who="luis", happened=True)
    assert state(engine, run) == "cancelled"
    assert engine.waiting() == []


def test_the_history_says_who_and_what(engine_for: Make) -> None:
    engine = engine_for(approval())
    run = engine.start("f", "k", 1, who="ana")
    drain(engine)
    engine.decide(run, "_show", who="luis", yes=True, seen=asked(engine)["seen"], note="ok")
    drain(engine)
    told = [(e["step"], e["what"], e["who"]) for e in engine.look(run)["events"]]
    assert told == [
        *((None, "started", "ana"), ("_show", "taken", "w1"), ("_show", "asked", None), ("_show", "yes", "luis")),
        *(("pay", "taken", "w1"), ("pay", "done", None), (None, "done", None)),
    ]


@pytest.mark.parametrize("ask", ["look", "again", "cancel"])
def test_asking_about_what_doesnt_exist(engine_for: Make, ask: str) -> None:
    engine = engine_for(flow_of())
    with pytest.raises(Refused, match="no process"):
        engine.look("x") if ask == "look" else getattr(engine, ask)("x", who="ana")
    run = engine.start("f", "k", None, who="ana")
    with pytest.raises(Refused, match="no step"):
        engine.resolve(run, "x", who="ana", happened=True)


def test_a_worker_works_without_permission_to_erase_nor_to_change_the_history(database: Open) -> None:
    """The permissions that docs/RUNBOOK.md says are enough."""
    owner = database()
    if not isinstance(owner, Postgres):
        pytest.skip("SQLite has no users")
    Engine(owner, [approval()]).create()
    schema = owner.db.execute("select current_schema() as s").fetchone()["s"]  # type: ignore[index]
    role = f"worker_{schema}"
    for order in (
        f"create role {role}",
        f"grant usage on schema {schema} to {role}",
        f"grant select, insert, update on run, step to {role}",
        f"grant select, insert on event, flow to {role}",
    ):
        owner.db.execute(order.encode())
    store = database()
    assert isinstance(store, Postgres)
    store.db.execute(f"set role {role}".encode())
    engine = Engine(store, [approval()])
    run = engine.start("f", "k", 1, who="ana")
    drain(engine)
    engine.decide(run, "_show", who="luis", yes=True, seen=asked(engine)["seen"])
    drain(engine)
    assert state(engine, run) == "done"
    for order in ("delete from event", "update event set who = 'nobody'", "delete from run", "create table mine ()"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            store.db.execute(order.encode())
    store.db.close()
    owner.db.execute(f"drop owned by {role}".encode())
    owner.db.execute(f"drop role {role}".encode())
