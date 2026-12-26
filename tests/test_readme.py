"""What the README says to try, as it is written there, and the numbers it gives."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from lab.deaths import every_death, loom, saving, script, summary
from loom import Engine, SQLite, one

ROOT = Path(__file__).parent.parent
RECORDED = json.loads((ROOT / "lab" / "deaths.json").read_text())


@pytest.mark.parametrize("name", ["README.md", "README.es.md"])
def test_the_code_in_the_readme_pays_what_was_approved(name: str, tmp_path: Path) -> None:
    [code] = re.findall(r"```python\n(.*?)```", (ROOT / name).read_text(), re.S)
    code = code.replace("Postgres(", "file_instead(").replace("work(engine", "tidy(engine")
    orders: list[dict[str, Any]] = []

    def file_instead(dsn: str) -> SQLite:
        return SQLite(str(tmp_path / "loom.db"))

    def tidy(engine: Engine, who: str) -> None:
        engine.create()

    answer = SimpleNamespace(cost=21000, data={"total": 48200, "supplier": "Aceros del Norte"})
    there: dict[str, Any] = {
        "file_instead": file_instead,
        "tidy": tidy,
        "ask_a_model": lambda file: answer,
        "bank": SimpleNamespace(pay=lambda **order: orders.append(order)),
    }
    before, start = code.split("engine.start(")
    exec(before + "engine.create()\nrun = engine.start(" + start, there)
    engine = there["engine"]
    while one(engine, "w"):
        pass
    [asked] = engine.waiting()
    engine.decide(asked["run"], "approve", who="luis", yes=True, seen=asked["seen"])
    while one(engine, "w"):
        pass
    assert orders == [{"pay": 48200, "to": "Aceros del Norte", "key": f"{there['run']}/pay"}]
    assert engine.look(there["run"])["state"] == "done"


@pytest.mark.parametrize("name", ["README.md", "README.es.md"])
def test_the_table_is_what_was_measured(name: str) -> None:
    rows = re.findall(r"^\| .*? \| \**([\d,]+)\** \| \**(\d+)\** \| (\d+) \|$", (ROOT / name).read_text(), re.M)
    columns = ("deaths", "payment twice", "a person had to look")
    assert rows == [tuple(f"{RECORDED['pairs'][way][c]:,}" for c in columns) for way in ("script", "saving", "loom")]


def test_what_was_measured_still_comes_out_the_same() -> None:
    """The deaths one by one. The pairs take minutes: they have their own job in CI."""
    assert {way.__name__: summary(every_death(way)) for way in (script, saving, loom)} == RECORDED["one"]
    for told in RECORDED.values():
        assert [told["loom"][f"{what} {how}"] for what in ("payment", "email") for how in ("twice", "never")] == [0, 0, 0, 0]
