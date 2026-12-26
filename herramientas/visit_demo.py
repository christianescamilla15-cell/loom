"""Visits the demo as a person would: starts it, unplugs it, answers, and checks what ended up happening outside.

demo/build.sh && python herramientas/visit_demo.py demo/dist [--shots FOLDER]
python herramientas/visit_demo.py https://...        # the one that is already published
"""
# mypy: ignore-errors

from __future__ import annotations

import base64
import json
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager, nullcontext
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import ClassVar

CHROME = shutil.which("google-chrome") or shutil.which("chromium")
LIMIT_S = 120

SCRIPT = """(async () => {
  const $ = (s) => document.querySelector(s);
  const until = async (ready, what) => {
    for (let i = 0; i < 800; i++) { if (ready()) return; await new Promise((r) => setTimeout(r, 25)); }
    throw new Error(`never: ${what} · ${$('#status').textContent} · ${$('#ask').innerText}`);
  };
  const click = async (s) => { await until(() => $(s).checkVisibility() && !$(s).disabled, s); $(s).click(); };
  const asked = async (what) => { await until(() => (document.querySelector('#ask').dataset.mark ?? '') === what, what); return $('#ask').innerText; };
  const answer = (yes) => $(`#ask [value=${yes ? 'yes' : 'no'}]`).click();
  const end = async () => {
    await until(() => 'ended' in document.documentElement.dataset, 'the end');
    const times = Object.fromEntries([...document.querySelectorAll('.lane li')].map((c) => [c.id, c.querySelectorAll('.holes i').length]));
    return { verdict: $('#verdict').textContent, paid: [$('#loom-payment').textContent, $('#script-payment').textContent], times,
      harm: [...document.querySelectorAll('[data-harm]')].map((n) => n.id) };
  };
  await until(() => 'ready' in document.documentElement.dataset, 'turning on');
  await until(() => $('#measured').rows.length === 4, 'the table');
  const r = { lang: document.documentElement.lang, table: $('#measured').rows[3].innerText };

  // Unplugged right after paying. Loom asks, and the person says what the bank says.
  await click('#begin');
  await asked('bothapprovefalse');
  await click('#worst');
  answer(true);
  r.doubt = await asked('loompaytrue');
  answer(true);
  r.forgot = await asked('scriptapprovefalse');
  answer(true);
  r.worst = await end();

  // Unplugged twice, early on: nothing had been paid yet.
  await click('#begin');
  await until(() => $('#loom-read').dataset.state === 'doing', 'reading');
  await click('#cut');
  await until(() => $('#script-agreed').dataset.state === 'doing', 'the deal');
  await click('#cut');
  await asked('bothapprovefalse');
  answer(true);
  r.early = await end();

  // The person says no.
  await click('#begin');
  await asked('bothapprovefalse');
  answer(false);
  r.no = await end();

  // The person is wrong about the bank.
  await click('#begin');
  await asked('bothapprovefalse');
  await click('#worst');
  answer(true);
  await asked('loompaytrue');
  answer(false);
  await asked('scriptapprovefalse');
  answer(true);
  r.wrong = await end();
  r.broken = [...document.querySelectorAll('main *')].filter((n) => /undefined|\\[object|NaN/.test(n.textContent)).length;
  return r;
})()"""


class _AsPublished(SimpleHTTPRequestHandler):
    """The folder with the headers of its `vercel.json`: the page has to work under its own rules."""

    extensions_map: ClassVar[dict[str, str]] = {
        **SimpleHTTPRequestHandler.extensions_map,
        ".mjs": "text/javascript",
        ".wasm": "application/wasm",
    }

    def end_headers(self) -> None:
        rules = json.loads((Path(self.directory) / "vercel.json").read_text(encoding="utf-8"))["headers"]
        for header in next(r["headers"] for r in rules if r["source"] == "/(.*)"):
            self.send_header(header["key"], header["value"])
        super().end_headers()

    def log_message(self, *_) -> None:
        """What the page asks for is of no interest here."""


@contextmanager
def _serve(folder: Path) -> Iterator[str]:
    with ThreadingHTTPServer(("127.0.0.1", 0), partial(_AsPublished, directory=str(folder))) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        yield f"http://127.0.0.1:{server.server_port}/"
        server.shutdown()


@contextmanager
def _chrome(profile: str) -> Iterator[tuple[Callable[..., dict], list[dict]]]:
    """Hands over `ask(method, **values)`, and the list of everything that Chrome says."""
    chrome = subprocess.Popen(
        [
            "sh",
            "-c",
            'exec "$@" 3<&0 4>&1 >/dev/null 2>&1',
            "sh",
            CHROME,
            "--headless=new",
            "--remote-debugging-pipe",
            f"--user-data-dir={profile}",
            "--no-first-run",
            "--force-prefers-reduced-motion",
            "about:blank",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
    )
    alarm = threading.Timer(LIMIT_S, chrome.kill)  # If it gets stuck, it fails instead of hanging.
    alarm.start()
    told: list[dict] = []
    session: dict[str, str] = {}

    def messages() -> Iterator[dict]:
        rest = b""
        while chunk := chrome.stdout.read1():
            *whole, rest = (rest + chunk).split(b"\0")
            yield from map(json.loads, whole)
        raise SystemExit(f"Chrome closed, or it didn't end in {LIMIT_S} s")

    pending = messages()

    def ask(method: str, until: str | None = None, **values) -> dict:
        number = len(told) + 1
        order = {"id": number, "method": method, "params": values, **session}
        chrome.stdin.write(json.dumps(order).encode() + b"\0")
        chrome.stdin.flush()
        answer, arrived = None, until is None
        while answer is None or not arrived:
            told.append(message := next(pending))
            answer = message if message.get("id") == number else answer
            arrived = arrived or message.get("method") == until
        if "error" in answer:
            raise SystemExit(f"{method}: {answer['error']}")
        return answer["result"]

    try:
        page = ask("Target.createTarget", url="about:blank")["targetId"]
        session["sessionId"] = ask("Target.attachToTarget", targetId=page, flatten=True)["sessionId"]
        yield ask, told
    finally:
        alarm.cancel()
        chrome.kill()
        chrome.communicate()


def visit(where: str, lang: str, shots: Path | None) -> tuple[dict, list[str]]:
    """What the visit saw, and the errors left in the console."""
    with (
        tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile,
        nullcontext(where) if where.startswith("https://") else _serve(Path(where).resolve()) as root,
        _chrome(profile) as (ask, told),
    ):
        for domain in ("Page", "Runtime", "Log"):
            ask(f"{domain}.enable")

        def run(script: str) -> dict:
            seen = ask("Runtime.evaluate", expression=script, awaitPromise=True, returnByValue=True)
            if "exceptionDetails" in seen:
                raise SystemExit(f"{lang}: {seen['exceptionDetails'].get('exception', {}).get('description')}")
            return seen["result"].get("value")

        def shot(name: str, width: int) -> None:
            size = {"width": width, "deviceScaleFactor": 1, "mobile": width < 600}
            ask("Emulation.setDeviceMetricsOverride", height=900, **size)
            ask("Emulation.setDeviceMetricsOverride", height=run("document.documentElement.scrollHeight"), **size)
            (shots / f"{lang}-{name}-{width}.png").write_bytes(base64.b64decode(ask("Page.captureScreenshot", format="png")["data"]))
            if (over := run("document.documentElement.scrollWidth - innerWidth")) > 0:
                raise SystemExit(f"{lang} at {width}: the page goes {over} px over the side")

        ask("Page.navigate", until="Page.loadEventFired", url=f"{root}?lang={lang}&pace=0.12")
        if shots:
            parts = SCRIPT.split("  // Unplugged twice")[0]
            for name, last in (
                ("asks", "await asked('bothapprovefalse');"),
                ("doubt", "r.doubt = await asked('loompaytrue');"),
                ("end", "r.worst = await end();"),
            ):
                run(parts.split(last)[0] + last + "})()")
                for width in (1440, 390):
                    shot(name, width)
                ask("Page.navigate", until="Page.loadEventFired", url=f"{root}?lang={lang}&pace=0.12&{name}")
        seen = run(SCRIPT)
        wrong = [
            m["params"]["entry"]["text"] for m in told if m.get("method") == "Log.entryAdded" and m["params"]["entry"]["level"] == "error"
        ]
        thrown = [m["params"]["exceptionDetails"] for m in told if m.get("method") == "Runtime.exceptionThrown"]
        return seen, wrong + [t.get("exception", {}).get("description", "exception") for t in thrown]


def check(v: dict, lang: str) -> list[str]:
    """What wasn't seen, of what had to be seen."""
    es = lang == "es"
    deaths = json.loads((Path(__file__).parent.parent / "lab" / "deaths.json").read_text())["pairs"]["loom"]
    checks = {
        "the language asked for": v["lang"] == lang,
        "the table says what the test measured": f"{deaths['deaths']:,}" in v["table"]
        and str(deaths["a person had to look"]) in v["table"],
        "after dying while paying, Loom asks": ("¿Se pagó o no?" if es else "Was it paid or not?") in v["doubt"],
        "the script asks again what was already answered": ("no se acuerda" if es else "doesn’t remember") in v["forgot"],
        "Loom paid once and the script twice": v["worst"]["paid"] == ["48,200", "48,200 + 48,200"] and "96,400" in v["worst"]["verdict"],
        "Loom didn't repeat anything": all(v["worst"]["times"][f"loom-{s}"] == 1 for s in ("read", "agreed", "approve", "pay", "tell")),
        "the script repeated reading and paying": v["worst"]["harm"] == ["script-read", "script-pay", "script-model", "script-payment"],
        "dying early, each paid once": v["early"]["paid"] == ["48,200", "48,200"],
        "and the script asked the AI again": v["early"]["times"]["script-read"] >= 2,
        "after a no, nobody pays": v["no"]["paid"] == (["ninguno"] * 2 if es else ["none"] * 2),
        "a wrong answer pays twice, and it says so": v["wrong"]["paid"][0] == "48,200 + 48,200"
        and ("porque la persona" if es else "because the person") in v["wrong"]["verdict"],
        "no broken texts": v["broken"] == 0,
    }
    return [what for what, good in checks.items() if not good]


def main() -> int:
    if CHROME is None:
        print("it needs google-chrome or chromium", file=sys.stderr)
        return 2
    shots = Path(sys.argv[sys.argv.index("--shots") + 1]) if "--shots" in sys.argv else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    bad = 0
    for lang in ("es", "en"):
        seen, errors = visit(sys.argv[1], lang, shots)
        wrong = check(seen, lang) + [f"the console said: {e}" for e in errors]
        for what in wrong:
            print(f"{lang}: WRONG · {what}")
        print(json.dumps(seen, ensure_ascii=False, indent=1) if wrong else f"{lang}: good")
        bad += len(wrong)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
