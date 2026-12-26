# Loom

**Long processes with steps of AI that survive a crash, don't pay twice, wait for a person and don't overspend.**

[Leer en español](README.es.md) · [Unplug it yourself](https://ch-demo-loom.vercel.app/?lang=en)

An invoice comes in. A model reads it, a person approves it, it gets paid, the supplier is told. If the program dies while
paying, a script can't tell whether it paid. Starting over pays again; so does saving progress after each step, because the
crash can fall between the payment and the note that says so.

We killed the same process at every point where it can die, turned it on again, and killed it again:

| | Pairs of deaths | Paid twice | A person had to look |
|---|---:|---:|---:|
| A script that starts over | 36 | 27 | 0 |
| A script that saves its progress | 140 | 34 | 0 |
| **Loom** | **3,029** | **0** | 840 |

Every process ended, and every one paid. The last column is the price: when it dies while doing something that can't be undone,
Loom asks instead of guessing. The numbers are in [lab/deaths.json](lab/deaths.json) and `python -m lab.deaths` makes them again.

## What it looks like

```python
from loom import Engine, Flow, Postgres, usd, work

flow = Flow("invoice", version=1)


@flow.step(cost=usd("0.03"))  # the most one try can cost
def read(job):
    answer = ask_a_model(job.input["file"])
    job.spent(answer.cost)
    return answer.data


@flow.ask(after=read, answer=3 * 24 * 3600)  # three days to say yes or no
def approve(job):
    return {"pay": job[read]["total"], "to": job[read]["supplier"]}


@flow.step(after=approve, once=True)  # it can't be undone
def pay(job):
    return bank.pay(**job[approve], key=job.key)


engine = Engine(Postgres("postgresql://..."), [flow])
engine.start("invoice", "F-1041", {"file": "F-1041.pdf"}, who="ana", budget=usd("0.10"))
work(engine, "worker-1")  # as many of these as you want, on as many machines
```

The whole example, with a recorded answer so that it costs nothing, is in [examples/invoice.py](examples/invoice.py):

```bash
pip install -e .
export LOOM_APP=examples.invoice:app
loom create
loom --who ana start invoice F-1041 '{"file": "F-1041.pdf", "supplier": "Aceros del Norte"}' --budget 0.10
loom work --until-idle
loom waiting                                    # the approval, and the mark of what is being approved
loom --who luis yes RUN approve MARK
```

## What it promises

- **What was done isn't done again.** Each result is kept with the step that gave it, and the next one reads it from there.
- **What can't be undone isn't repeated on a guess.** If a payment was left halfway, it stops and asks a person. Only an error
  that says "nothing happened" (`NotDone`) lets it try again alone.
- **A yes is for what that person saw.** What gets paid is what was shown, not what the model says later. Whoever starts a
  process can't approve it, and silence is never a yes.
- **The money is set aside before spending it.** Without budget left, the step doesn't start. What a failed try may have cost counts as spent.
- **A process ends with the version it began with.** A version can't change its steps.
- **Whoever arrives late doesn't count.** Each step has a time. When it runs out the step is cut, and its result no longer changes what was settled.
- **Everything leaves a line**, in the same transaction that makes the change: who, what and when.

Each one has its test, on SQLite and on PostgreSQL, and [herramientas/sabotage.py](herramientas/sabotage.py) removes the 41 defences one
by one to check that a test notices. In another test, eight workers go through 150 processes while one of them is killed
every moment: all of them end, and each one pays once.

## What it doesn't do

- **It doesn't ask the bank.** When there is a doubt, somebody has to look. If whoever you call recognizes a repeated order, hand it
  `job.key`, which is the same on every try, and declare the step as repeatable: then there is nothing to ask.
- **It doesn't correct the person.** If they say it wasn't paid and it was, it gets paid twice.
- **A repeatable step can happen twice**, so it can be charged twice. That is why it has to be declared.
- **The cut needs the main thread and Linux or macOS.** Anywhere else, give each call its own time limit, shorter than `within`.
- **It doesn't check who you are.** `who` is what your system says. Whoever can write in the database can change the history.
- **What goes in stays written in plain text**: inputs, results and errors. Don't put secrets there.
- **It is new.** It has run in tests, not in a company yet.

If you already use Temporal, DBOS or Restate, stay there: they do this and much more. Loom is for whoever wants it in fewer than 600 lines
that can be read in one sitting, with only the PostgreSQL they already have.

## Inside

Four files: [flow.py](loom/flow.py) (what a process is), [engine.py](loom/engine.py) (how it moves), [store.py](loom/store.py)
(SQLite and PostgreSQL) and [worker.py](loom/worker.py). Why it is like this: [docs/adr](docs/adr). How it is run and what to do
when something stops: [docs/RUNBOOK.md](docs/RUNBOOK.md).

```bash
pip install -e '.[dev]'
pytest -m "not slow"                            # LOOM_PG=postgresql://... for the other half
```

MIT. If you find a hole: [SECURITY.md](SECURITY.md).
