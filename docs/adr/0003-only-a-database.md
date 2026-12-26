# 0003. Only a database

Decided on 26 December 2026.

**The problem.** The usual thing is a queue for the work and a database for the results. They are two places that have to agree, and a crash
between the two leaves a finished step that nobody continues, or one that gets done twice.

**What we do.** The step, its result, the money and its line of history change in one transaction, in PostgreSQL. A worker finds its next step
with `for update skip locked`, so that two never wait for each other for the same one. Everything that has to happen at some time (a retry, a
worker that went silent, an answer that never came) is the same column, `due`: there is one clock, the one in the database, and one question,
"whose time has come?".

**What it costs.** Each step makes two transactions, and a worker with nothing to do asks once a second. For thousands of steps a second,
this isn't the tool.

SQLite is there to try it, for the tests, and for the page, where the same engine runs inside the browser.
