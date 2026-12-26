# Security

## If you found a hole

[Tell me in private](https://github.com/christianescamilla15-cell/loom/security/advisories/new). Don't open an issue. You will get an
answer within three days, and your name in the notice if you want it.

The most useful is something that runs: a test that fails, or another point where killing it makes it pay twice.

**Counts as a hole:** a step with `once=True` that happens twice without a person having said that it hadn't happened, a yes that counts for
something other than what was shown, whoever started a process approving it, a late result changing what was settled, or spending over the limit
without having said so.

**Is already known:** what the [README](README.md#what-it-doesnt-do) says it doesn't do. In particular, `who` is whatever your system says, and
whoever can write in the database can change everything.

## Versions

Only the latest one gets fixes. No security firm has reviewed it.
