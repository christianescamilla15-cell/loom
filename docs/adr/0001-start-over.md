# 0001. Start over

Decided on 26 December 2026.

**The problem.** The first Loom was a platform of agents: 59,000 lines of Python in its server alone, with dozens of agents, memory,
connectors and a panel. Its README promised to recover from failures. Before publishing it we read it as somebody who is about to trust it with a
payment:

- The function that takes up a process again skipped the steps that were done, but didn't bring back their results: the next step worked with
  nothing, and nobody was told.
- No part of the program called it. After a crash, a cleaning task marked the process as failed, and that was all.
- No test touched it.

**What we do.** We kept the one promise that a client would pay for, and wrote only that: a process that survives a crash without repeating
what can't be undone. Fewer than 600 lines, and a test that kills it at every point.

**What we lost.** The agents, the panel, the connectors, the memory. Whoever needs an agent writes it inside a step, with whatever library
they like. What was there isn't published.
