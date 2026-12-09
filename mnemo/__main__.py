"""MNEMO command line.

    python -m mnemo serve [--data DIR] [--port 7860] [--no-llm] [--open]   the holographic interface
    python -m mnemo chat  [--data DIR] [--no-llm]                          talk in the terminal
    python -m mnemo demo  [--data DIR] [--days 30] [--seed 3]              pre-train on a simulated person, then serve
    python -m mnemo forget "phrase" [--data DIR]                           erase and retrain without it
"""
from __future__ import annotations

import argparse
import os
import sys
import webbrowser
from pathlib import Path

DEFAULT_DATA = Path(os.environ.get("MNEMO_DATA", Path.home() / ".mnemo"))


def _env() -> None:
    env = Path(".env")
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip().strip('"'))


def serve(a) -> None:
    import uvicorn

    from .server import create_app
    token = os.environ.get("MNEMO_TOKEN")
    if a.host not in ("127.0.0.1", "localhost", "::1") and not token:
        sys.exit(f"Refusing to listen on {a.host} without MNEMO_TOKEN: anyone on the network could read your mind. "
                 "Set MNEMO_TOKEN, or keep the default --host 127.0.0.1.")
    app = create_app(a.data, use_llm=False if a.no_llm else None)
    mind = app.state.mind
    print(f"MNEMO  data: {a.data}  messages so far: {mind.n_user}  parameters: {mind.total_params():,}  "
          f"Claude: {'on' if mind.llm_on else 'off (offline brain)'}")
    url = f"http://{a.host}:{a.port}" + (f"/#token={token}" if token else "")
    print(f"open {url}")
    if a.open:
        webbrowser.open(url)
    uvicorn.run(app, host=a.host, port=a.port, log_level="warning")


def chat(a) -> None:
    from .mind import MindConfig, Mnemo
    m = Mnemo(a.data, MindConfig(use_llm=False if a.no_llm else None))
    print("MNEMO (type /sleep, /forget <phrase>, /good, /bad, /quit)")
    last = None
    while True:
        try:
            text = input("you  > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            continue
        if text == "/quit":
            break
        if text == "/sleep":
            print("     ", m.sleep())
            continue
        if text.startswith("/forget "):
            print("     ", m.forget(text[8:]))
            continue
        if text in ("/good", "/bad") and last:
            print("      learned.", m.feedback(last, 1 if text == "/good" else -1)["predicted"])
            continue
        r = m.chat(text)
        last = r["reply_id"]
        print("mnemo>", r["reply"])
        for s in r["trace"]:
            print(f"        {s['stage']:<10} {s['summary']}")


def demo(a) -> None:
    import random

    from .mind import MindConfig, Mnemo
    from .sim import Persona, conversation, rate
    m = Mnemo(a.data, MindConfig(use_llm=False))
    if m.n_user == 0:
        p, rng = Persona(a.seed), random.Random(a.seed)
        print(f"teaching MNEMO {a.days} days of a simulated person (seed {a.seed})...")
        for ts, text, _meta in conversation(p, days=a.days, start=__import__("time").time() - a.days * 86400):
            out = m.chat(text, ts=ts)
            if rng.random() < 0.4:
                m.feedback(out["reply_id"], rate(p, out["reply"], rng), ts=ts)
        m.sleep()
        if not m.name:
            m.hatch("Echo")
        m.save()
        print(f"done: {m.n_user} messages, {m.total_params():,} parameters, stage {m.stage()['stage']['name']}")
    m.memory.db.close()
    a.no_llm = True
    serve(a)


def forget(a) -> None:
    from .mind import MindConfig, Mnemo
    m = Mnemo(a.data, MindConfig(use_llm=False))
    print(m.forget(a.phrase))


def main(argv=None) -> None:
    _env()
    ap = argparse.ArgumentParser(prog="mnemo", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name, fn in (("serve", serve), ("chat", chat), ("demo", demo), ("forget", forget)):
        p = sub.add_parser(name)
        p.set_defaults(fn=fn)
        p.add_argument("--data", type=Path, default=DEFAULT_DATA if name != "demo" else Path("demo_data"))
        if name in ("serve", "demo"):
            p.add_argument("--host", default="127.0.0.1")
            p.add_argument("--port", type=int, default=7860)
            p.add_argument("--open", action="store_true")
        if name in ("serve", "chat"):
            p.add_argument("--no-llm", action="store_true")
        if name == "demo":
            p.add_argument("--days", type=int, default=30)
            p.add_argument("--seed", type=int, default=3)
        if name == "forget":
            p.add_argument("phrase")
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
