#!/usr/bin/env bash
# Runs the commands of the README as they are there, answering what they ask, and checks that the invoice got paid.
set -euo pipefail
cd "$(dirname "$0")/.."
here=$PWD
block=$(sed -n '/^```bash$/,/^```$/p' README.md | sed '/^```$/q' | grep -v '^```\|^pip ')
there=$(mktemp -d) && trap 'rm -rf "$there"' EXIT
cp -r examples "$there/" && cd "$there"
eval "$(grep -v ' yes ' <<<"$block")" > said
cat said
run=$(sed -n 's/^  run \([0-9a-f]*\) .*/\1/p' said)
mark=$(sed -n 's/^  seen \([0-9a-f]*\) .*/\1/p' said)
eval "$(grep ' yes ' <<<"$block" | sed "s/RUN/$run/; s/MARK/$mark/")"
loom work --until-idle
loom look "$run" | tee said
grep -q ' · done · ' said
echo "good: the README of $here does what it says"
