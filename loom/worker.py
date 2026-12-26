"""Whoever does the work. There can be as many as needed, in as many machines as needed."""

from __future__ import annotations

import signal
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from loom.engine import Engine
from loom.flow import NotDone, written


class TimeUp(BaseException):
    """Not an ordinary error, so that no `except Exception` inside a step can keep it going."""


@contextmanager
def _within(seconds: float) -> Iterator[None]:
    """Cuts the step when its time runs out: by then, somebody may be looking at whether it happened, and it can't happen later.

    It needs the main thread and a system with alarms. Without them, the call to the outside has to bring its own limit.
    """
    if not hasattr(signal, "setitimer") or threading.current_thread() is not threading.main_thread():
        yield
        return

    def up(*_: object) -> None:
        raise TimeUp(f"it took more than {seconds:g} s")

    before = signal.signal(signal.SIGALRM, up)
    signal.setitimer(signal.ITIMER_REAL, seconds)
    try:
        yield
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
        signal.signal(signal.SIGALRM, before)


def one(engine: Engine, who: str) -> bool:
    """Does the next step, if there is one. An error in a step belongs to its process, never to the worker."""
    job = engine.take(who)
    if job is None:
        return False
    try:
        with _within(job.step.within):
            output = job.step.does(job)
        written(output)  # Something that can't be written down can't be kept, and here there is still time to say so.
    except NotDone as nothing:
        engine.fail(job, nothing, sure=True, again=nothing.again)
    except (Exception, TimeUp) as error:
        engine.fail(job, error)
    else:
        engine.finish(job, output)
    return True


def work(engine: Engine, who: str, *, pause: float = 1.0, stop: Callable[[], bool] = lambda: False) -> None:
    """Until told to stop, and then it first ends the step it is on."""
    while not stop():
        if not one(engine, who):
            time.sleep(pause)
