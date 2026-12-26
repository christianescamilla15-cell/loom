"""What a process is made of: its steps, what each one waits for, and which ones can't be undone."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

type Work = Callable[[Job], object]


class NotDone(Exception):
    """A step raises it when it is SURE that nothing happened outside. Any other error leaves the question open."""

    def __init__(self, why: str, *, again: bool = True) -> None:
        super().__init__(why)
        self.again = again


def usd(amount: str | int) -> int:
    """Dollars as whole millionths: a call to a model can cost less than a cent, and money isn't added up in floats."""
    millionths = Decimal(amount) * 1_000_000
    if millionths < 0 or millionths != millionths.to_integral_value():
        raise ValueError(f"{amount} isn't an amount of whole millionths")
    return int(millionths)


@dataclass(frozen=True)
class Step:
    name: str
    does: Work
    after: tuple[str, ...]
    once: bool  # Doing it twice does harm: a payment, an email. Nobody repeats it without knowing.
    answer: float | None  # Seconds a person has to say yes or no to what `does` shows. None: nobody is asked.
    within: float  # Seconds it may take. After that, whoever was doing it is taken for dead.
    tries: int
    cost: int  # The most that one try can cost.


@dataclass
class Job:
    """One try at one step, and all that the step gets to know."""

    run: str
    step: Step
    attempt: int
    input: Any
    before: Mapping[str, Any]
    cost: int | None = field(default=None, init=False)

    @property
    def key(self) -> str:
        """The same on every try. Hand it to whoever you call, so that they can also tell a repeated order."""
        return f"{self.run}/{self.step.name}"

    def __getitem__(self, step: Callable[..., object] | str) -> Any:
        return self.before[_name(step)]

    def spent(self, amount: int) -> None:
        """What it really cost. If the step says nothing, the most it could cost is what gets charged."""
        self.cost = (self.cost or 0) + amount


class Flow:
    def __init__(self, name: str, version: int) -> None:
        self.name, self.version = name, version
        self.steps: dict[str, Step] = {}

    def step[F: Work](
        self,
        *,
        after: Callable[..., object] | str | tuple[Callable[..., object] | str, ...] = (),
        once: bool = False,
        within: float = 60,
        tries: int = 5,
        cost: int = 0,
    ) -> Callable[[F], F]:
        return self._add(after, once=once, answer=None, within=within, tries=tries, cost=cost)

    def ask[F: Work](
        self,
        *,
        after: Callable[..., object] | str | tuple[Callable[..., object] | str, ...] = (),
        answer: float,
        within: float = 60,
    ) -> Callable[[F], F]:
        """A step that ends when a person says yes. The function returns what that person gets to see."""
        return self._add(after, once=False, answer=answer, within=within, tries=5, cost=0)

    def _add[F: Work](self, after: Any, **how: Any) -> Callable[[F], F]:
        names = tuple(_name(a) for a in (after if isinstance(after, tuple) else (after,)))

        def keep(does: F) -> F:
            name = _name(does)
            if name in self.steps:
                raise ValueError(f"there are two steps called {name}")
            # A step can only wait for one that is already written, so a circle can't even be written down.
            if missing := [a for a in names if a not in self.steps]:
                raise ValueError(f"{name} waits for {', '.join(missing)}, which isn't above it")
            self.steps[name] = Step(name, does, names, **how)
            return does

        return keep

    def before(self, name: str) -> set[str]:
        """Everything that is surely done when this step starts."""
        direct = self.steps[name].after
        return set(direct).union(*(self.before(a) for a in direct))

    def shape(self) -> str:
        """What must not change under runs that are halfway: the steps, their order, and what is done only once."""
        steps = [[s.name, sorted(s.after), s.once, s.answer is not None] for s in self.steps.values()]
        return digest(sorted(steps))


def written(value: object) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value: object) -> str:
    return hashlib.sha256(written(value).encode()).hexdigest()[:16]


def _name(step: Callable[..., object] | str) -> str:
    return step if isinstance(step, str) else step.__name__
