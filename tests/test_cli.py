"""The process of the README, from a terminal, with a doubt and a payment in the middle."""

from __future__ import annotations

import re
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest

from loom import Engine, SQLite
from loom.cli import main

ROOT = Path(__file__).parent.parent


@pytest.fixture(autouse=True)
def _there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(ROOT))
    monkeypatch.setenv("LOOM_APP", "examples.invoice:app")


def test_an_invoice_from_the_file_to_the_payment(capsys: pytest.CaptureFixture[str]) -> None:
    def loom(*words: str, who: str = "ana", code: int = 0) -> str:
        assert main(["--who", who, *words]) == code
        said = capsys.readouterr()
        return said.err if code else said.out

    loom("create")
    data = '{"file": "F-1041.pdf", "supplier": "Aceros del Norte"}'
    assert "how much it may spend" in loom("start", "invoice", "F-1041", data, code=1)
    run = loom("start", "invoice", "F-1041", data, "--budget", "0.01").strip()
    loom("work", "--until-idle")
    assert "more money?" in loom("waiting")
    loom("allow", run, "0.10")
    loom("work", "--until-idle")
    said = loom("waiting")
    assert '"pay": 48200' in said
    seen = re.findall(r"seen (\w+)", said)[0]
    assert "somebody else" in loom("yes", run, "approve", seen, code=1)
    loom("yes", run, "approve", seen, "--note", "as agreed", who="luis")
    loom("work", "--until-idle")
    assert loom("waiting") == ""
    told = loom("look", run)
    assert "done · spent 0.021000 of 0.100000 USD" in told
    assert "approve · yes · luis · as agreed" in told


def test_a_doubt_a_no_and_a_cancellation(capsys: pytest.CaptureFixture[str]) -> None:
    data = '{"file": "a.pdf", "supplier": "x"}'
    main(["create"])
    from examples.invoice import app

    for key in "abc":
        main(["--who", "ana", "start", "invoice", key, data, "--budget", "1"])
    a, b, c = capsys.readouterr().out.split()
    main(["work", "--until-idle"])
    engine = app()
    seen = {row["run"]: row["seen"] for row in engine.waiting()}
    main(["--who", "luis", "no", b, "approve", seen[b]])
    main(["cancel", c, "--why", "duplicate"])
    main(["--who", "luis", "yes", a, "approve", seen[a]])
    for word, *output in (("happened", '{"paid": 1}'), ("didnt",)):
        job = engine.take("w")
        assert job is not None
        engine.fail(job, TimeoutError())
        main(["waiting"])
        assert "did it happen?" in capsys.readouterr().out
        main([word, a, job.step.name, *output])
    main(["work", "--until-idle"])
    assert [engine.look(run)["state"] for run in (a, b, c)] == ["done", "rejected", "cancelled"]
    main(["look", b])
    assert "said no to approve" in capsys.readouterr().out
    with pytest.raises(SystemExit):
        main([])


def test_told_to_stop_it_first_ends_the_step_it_is_on(tmp_path: Path) -> None:
    (tmp_path / "slow.py").write_text(
        "import time\nfrom loom import *\nflow = Flow('slow', 1)\n@flow.step()\ndef sleep(job):\n    open('in', 'w')\n    time.sleep(1)\n"
        "@flow.step(after=sleep)\ndef more(job): pass\ndef app(): return Engine(SQLite('slow.db'), [flow])\n"
    )
    command = [sys.executable, "-c", "from loom.cli import main; main()", "--app", "slow:app"]
    where = {"cwd": tmp_path, "env": {"PYTHONPATH": str(ROOT), "PATH": "/usr/bin:/bin"}}
    subprocess.run([*command, "create"], check=True, **where)  # type: ignore[call-overload]
    run = subprocess.run([*command, "start", "slow", "k", "1"], check=True, capture_output=True, text=True, **where)  # type: ignore[call-overload]
    worker = subprocess.Popen([*command, "work"], **where)  # type: ignore[call-overload]
    while not (tmp_path / "in").exists():
        time.sleep(0.02)
    worker.send_signal(signal.SIGTERM)
    assert worker.wait(timeout=10) == 0
    steps = Engine(SQLite(str(tmp_path / "slow.db")), []).look(run.stdout.strip())["steps"]
    assert (steps["sleep"]["state"], steps["more"]["state"]) == ("done", "ready")
