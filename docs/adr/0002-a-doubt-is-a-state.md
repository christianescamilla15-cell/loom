# 0002. A doubt is a state

Decided on 26 December 2026.

**The problem.** The program asks the bank for a payment and dies before writing down the answer. On the next start there are three
possibilities: the order never left, it left and was rejected, or it was paid. Nothing in our database tells them apart.

**What others do.** Most tools repeat the step ("at least once") and leave it to the step to be safe to repeat. That is right when the
other side recognizes a repeated order. Many banks, tax systems and mail servers don't.

**What we do.** Whoever writes the step says whether it can be undone. If it can't (`once=True`), being left halfway is a state of its own,
`unknown`, that only a person can end, or the same worker if it comes back with the result. An error doesn't end it either: a timeout is
also a "we don't know". The only error that lets it try again is `NotDone`, which the step raises when it is sure.

**What it costs.** In 840 of the 3,029 pairs of deaths somebody had to look. With real outages, which don't aim at the worst line, it is far
fewer, but it isn't zero. We prefer a question to a second payment.
