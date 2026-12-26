"""Removes each defence, one at a time, in a copy of the code, and runs the tests that should notice.

A defence whose absence no test notices is only a claim. Usage: python herramientas/sabotage.py [words]
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).parent.parent
ENGINE, FLOW, STORE, WORKER, CLI = (f"loom/{name}.py" for name in ("engine", "flow", "store", "worker", "cli"))
RULES, KILLED, CLI_TESTS = "tests/test_rules.py", "tests/test_killed.py", "tests/test_cli.py"

ALL = [
    # what, file, from, to, tests
    ("a payment is repeated if whoever was doing it died", ENGINE, "if plan.once:", "if False:", KILLED),
    ("a payment is repeated after an error that isn't sure", ENGINE, "if job.step.once and not sure:", "if False:", RULES),
    ("being sure that nothing happened is worth nothing", WORKER, "sure=True, again=nothing.again", "again=nothing.again", RULES),
    ("sure and for good is tried again", WORKER, "sure=True, again=nothing.again", "sure=True", RULES),
    ("a result that can't be written down is lost", WORKER, "        written(output)", "        repr(output)", RULES),
    ("a step goes on after its time", WORKER, "signal.setitimer(signal.ITIMER_REAL, seconds)", "pass", RULES),
    ("a step can ignore that its time ran out", WORKER, "class TimeUp(BaseException):", "class TimeUp(Exception):", RULES),
    ("a late result counts", ENGINE, 'step["attempt"] == job.attempt and ', "", RULES),
    ("a late result changes what was settled", ENGINE, ' and step["state"] in ("running", "unknown")', "", RULES),
    ("whoever comes back can't end the doubt", ENGINE, 'in ("running", "unknown"):', 'in ("running",):', RULES),
    ("two workers take the same step", ENGINE, 'step["due"] <= now and (job', "(job", RULES),
    ("the try isn't counted before starting", ENGINE, "attempt = attempt + 1", "attempt = attempt", RULES),
    ("no wait between tries", ENGINE, "min(2.0 ** (strikes - 1), LONGEST_WAIT)", "0", RULES),
    ("each wait is the same", ENGINE, "2.0 ** (strikes - 1)", "1.0", RULES),
    ("it tries forever", ENGINE, "if last or strikes >= ", "if last or strikes < 0 * ", RULES),
    ("taking it up again repeats what was done", ENGINE, "state in ('failed', 'asking')\"", "state in ('failed', 'asking', 'done')\"", RULES),
    ("a rejected one is taken up again", ENGINE, 'if its["state"] != "failed":', 'if its["state"] == "done":', RULES),
    ("starting twice makes two", ENGINE, '                return str(old["id"])', "                pass", RULES),
    ("starting again with other data goes unnoticed", ENGINE, 'if old["input"] != written(input):', "if False:", RULES),
    ("a version changes its steps", ENGINE, '[0]["shape"] != flow.shape():', '[0]["shape"] == "":', RULES),
    ("whether it can be undone isn't part of the version", FLOW, "sorted(s.after), s.once,", "sorted(s.after),", RULES),
    ("a worker takes a version it doesn't have", ENGINE, "and (run.flow, run.version) in (values {mine}) ", "and ({mine}) is not null ", RULES),
    ("a step waits for one that isn't there", FLOW, "if missing := [a for a in names if a not in self.steps]:", "if missing := []:", RULES),
    ("two steps with the same name", FLOW, "if name in self.steps:", "if False:", RULES),
    ("a step sees one that may not be done", ENGINE, "for name in flow.before(plan.name)}", "for name in done}", RULES),
    ("whoever starts it approves it", ENGINE, 'if its_run["who"] == who:', "if False:", RULES),
    ("a yes for something nobody saw", ENGINE, 'if digest(json.loads(its_step["output"])) != seen:', "if False:", RULES),
    ("a yes after the time ran out", ENGINE, 'if its_step["due"] <= self.store.now(ask):', "if False:", RULES),
    ("nobody answered, and it goes on", ENGINE, "self._set(ask, step, \"failed\", why=\"nobody answered in time\")", 'self._set(ask, step, "done")', RULES),
    ("a no doesn't end it", ENGINE, 'self._end(ask, run, "rejected",', 'self._note(ask, run, None, "rejected", None,', RULES),
    ("no limit of money", ENGINE, 'elif run["budget"] is not None and ', "elif False and ", RULES),
    ("the money isn't set aside before starting", ENGINE, 'ask("update run set spent = spent + ? where id = ?", plan.cost, run["id"])', "pass", RULES),
    ("a failed try costs nothing", ENGINE, "max(job.cost, job.step.cost)", "0", RULES),
    ("what it really cost isn't used", ENGINE, "job.step.cost if job.cost is None else job.cost)", "job.step.cost)", RULES),
    ("money is spent without having said how much", ENGINE, "if budget is None and any(", "if False and any(", RULES),
    ("the limit can be lowered", ENGINE, 'or budget <= its["budget"]:', "or False:", RULES),
    ("a cancelled one goes on", ENGINE, "(run.state = 'running' or step.state = 'running')", "(run.state <> '')", RULES),
    ("a doubt in a cancelled one is told to nobody", ENGINE, "(run.state = 'running' or step.state = 'running')", "run.state = 'running'", RULES),
    ("a cancelled one ends up done", ENGINE, "set state = 'done' where id = ? and state = 'running' returning", "set state = 'done' where id = ? returning", RULES),
    ("half a transaction stays", STORE, 'self.db.execute("begin immediate")', "pass", KILLED),
    ("told to stop, it leaves the step halfway", CLI, "signal.signal(told, lambda number, frame: stopped.append(number))", "pass", CLI_TESTS),
]  # fmt: skip


def notices(folder: Path, tests: str) -> str | None:
    command = [sys.executable, "-m", "pytest", "-x", "-q", "-m", "not slow", "-p", "no:cacheprovider", tests]
    said = subprocess.run(
        command, check=False, cwd=folder, capture_output=True, text=True, timeout=300, env={**os.environ, "PYTHONPATH": str(folder)}
    )
    failed = [line.split("::", 1)[1].split(" - ")[0] for line in said.stdout.splitlines() if line.startswith("FAILED")]
    if said.returncode > 1:
        raise RuntimeError(f"the tests didn't get to run:\n{said.stdout[-2000:]}{said.stderr[-500:]}")
    return failed[0] if failed else None


def main() -> int:
    lost = [what for what, file, old, _, _ in ALL if (ROOT / file).read_text().count(old) != 1]
    if lost:
        print("The line to sabotage isn't there exactly once: " + " · ".join(lost))
        return 2
    words = " ".join(sys.argv[1:])
    mine = [it for it in ALL if words in it[0]]
    unnoticed = 0
    for what, file, old, new, tests in mine:
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            for part in ("loom", "tests", "examples", "lab"):
                shutil.copytree(ROOT / part, folder / part, ignore=shutil.ignore_patterns("__pycache__"))
            shutil.copy(ROOT / "pyproject.toml", folder)
            (folder / file).write_text((ROOT / file).read_text().replace(old, new))
            who = notices(folder, tests)
        unnoticed += who is None
        print(f"noticed    {what}  <- {who}" if who else f"UNNOTICED  {what}", flush=True)
    print(f"{len(mine) - unnoticed} of {len(mine)} noticed")
    return 1 if unnoticed else 0


if __name__ == "__main__":
    raise SystemExit(main())
