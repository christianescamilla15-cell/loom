#!/usr/bin/env bash
# Puts the page together: what is in public/, the engine as it is, and Python for the browser, checked against its fingerprint.
#   demo/build.sh [folder]
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:-demo/dist}
version=314.0.8
fingerprint=9a52704e0ae5b07aaacb8e4fed9f1658e8024694a078695ea45ac79dee4cefcb
vendor=demo/vendor/pyodide-$version
if [ ! -d "$vendor" ]; then
  mkdir -p demo/vendor
  curl -fsSL "https://registry.npmjs.org/pyodide/-/pyodide-$version.tgz" -o demo/vendor/pyodide.tgz
  echo "$fingerprint  demo/vendor/pyodide.tgz" | sha256sum -c --quiet
  mkdir "$vendor" && tar xzf demo/vendor/pyodide.tgz -C "$vendor" --strip-components 1
fi
rm -rf "$out" && mkdir -p "$out/python"
cp -r demo/public/. "$out/"
cp lab/deaths.json "$out/"
cp "$vendor"/{pyodide.mjs,pyodide.asm.mjs,pyodide.asm.wasm,python_stdlib.zip,pyodide-lock.json} "$out/python/"
OUT="$out/loom.zip" python3 - <<'PY'
import os, pathlib, zipfile
files = [*sorted(pathlib.Path("loom").glob("*.py")), *sorted(pathlib.Path("examples").glob("*.py"))]
with zipfile.ZipFile(os.environ["OUT"], "w", zipfile.ZIP_DEFLATED) as pack:
    for name, path in [*((str(f), f) for f in files), ("stage.py", pathlib.Path("demo/stage.py"))]:
        pack.writestr(zipfile.ZipInfo(name), path.read_bytes())  # Without dates: the same code gives the same file.
PY
echo "$out"
