# Running it

## The first time

1. A database in PostgreSQL 16 or later, and two users: the one that owns the tables and the one that works. The second one needs
   `select, insert, update` on `run` and `step`, `select, insert` on `event` and `flow`, and nothing else. With that, workers can't erase the history.
2. A module with a function that returns the engine: `module:function`, in `LOOM_APP`. [examples/invoice.py](../examples/invoice.py) is one.
3. `loom create`, with the user that owns them. It can be run as many times as wanted.
4. `loom work`, as many as needed. If one ends with an error (the database went away, for example), whatever keeps it alive has to start it
   again: systemd with `Restart=always`, or Kubernetes. Told to stop with SIGTERM, it first ends its step: give it at least the longest `within`.

## Every day

`loom waiting` is the list of what needs a person. It is worth sending it somewhere people look at.

| It says | What happened | What to do |
|---|---|---|
| yes or no? | A step asks for approval | `loom yes RUN STEP MARK`, or `no`. The mark is that of what is shown: if it changed, look again |
| did it happen? | It was left halfway in something that can't be undone | Look at the other side. `loom happened RUN STEP '{"what": "it would have returned"}'` or `loom didnt RUN STEP` |
| more money? | The next step may cost more than what is left | `loom allow RUN 0.50`, or `loom cancel RUN` |

A failed process isn't in that list, because it isn't waiting for anybody: `select id, flow, key, why from run where state = 'failed'`. Once
what was wrong is fixed, `loom again RUN` takes it up where it failed.

## Changing a process that is already running

A version never changes its steps. For a new shape, write it with `version=2` and keep the old one next to it until this gives zero:
`select count(*) from run where version = 1 and state in ('running', 'failed')`. New processes start with the newest.

Changing what a step does inside, without changing the steps, doesn't need a new version. It also applies to the ones that are halfway.

## When something is wrong

- **Nothing moves.** `select state, count(*), min(due) from step group by state`. With `ready` steps overdue there are no workers, or the
  ones there are don't have that version. With `running` ones overdue, the same.
- **The same step fails over and over.** `loom look RUN` says each error. After its tries, the process stops by itself.
- **Too many doubts.** The time of that step (`within`) is too short, or something is killing the workers. Before raising it, look at how long the other
  side takes to answer.
- **The database was restored from a copy.** What happened after the copy did happen outside. Before starting the workers, go through the
  processes that were running at that time: the engine can't know.

## Keeping and erasing

`run.input`, `step.output`, `step.why` and `event.detail` hold what your steps received and returned, as it is. Decide how long they stay and
erase the finished processes: `event`, then `step`, then `run`.
