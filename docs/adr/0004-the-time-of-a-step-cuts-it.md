# 0004. The time of a step cuts it

Decided on 26 December 2026.

**The problem.** A worker isn't dead, only slow: it has been waiting for the bank for ten minutes. Meanwhile its time ran out, a person looked
at the bank, saw nothing and answered "it didn't happen". Somebody else pays. And then the slow one gets through.

**What we do.** The worker cuts its own step when `within` runs out, with an alarm of the system. The error isn't an `Exception`, so that an
`except Exception` inside the step can't swallow it and go on. When a person gets to look, nobody is still trying.

**What it doesn't cover.** An order that already left and that the other side is still processing: that is why the person has to look at an
answer from the other side and not only at an empty list. A machine that was suspended and wakes up later. Threads other than the main
one, and Windows, where there are no such alarms. In all of them the call needs its own limit, shorter than `within`.
