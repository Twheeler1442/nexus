"""Command line: nexus app | serve | doctor | token | backup | build-web | migrate-mnemo."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import threading
import webbrowser
from pathlib import Path


def main(argv: list[str] | None = None) -> None:
    if sys.stdout is None or sys.stderr is None:  # pythonw (the Windows launcher) has no console
        import os

        sys.stdout = sys.stdout or open(os.devnull, "w")  # noqa: SIM115
        sys.stderr = sys.stderr or open(os.devnull, "w")  # noqa: SIM115
    ap = argparse.ArgumentParser(prog="nexus", description="NEXUS: a local-first personal intelligence environment")
    ap.add_argument("--home", help="data folder (default ~/.nexus or $NEXUS_HOME)")
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("serve", help="start the local server and interface")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=7878)
    s.add_argument("--open", action="store_true", help="open the interface in a browser")
    s.add_argument("--fixture", action="store_true", help="enable the labelled test fixture so the pipeline runs without any API key")
    ap_app = sub.add_parser("app", help="start NEXUS (if it is not already running) and open it in its own window")
    ap_app.add_argument("--port", type=int, default=7878)
    ap_app.add_argument("--fixture", action="store_true", help="enable the labelled test fixture")
    sub.add_parser("doctor", help="check the installation")
    sub.add_parser("token", help="print the local API token")
    b = sub.add_parser("backup", help="write an encrypted backup")
    b.add_argument("--plain", action="store_true", help="do not encrypt")
    m = sub.add_parser("migrate-mnemo", help="import a MNEMO bot (mnemo.db, its folder, or a brain .json export) into the review queue")
    m.add_argument("path")
    a = ap.parse_args(argv)
    cmd = a.cmd or "serve"
    if cmd == "serve" and not hasattr(a, "host"):
        a = ap.parse_args((argv or sys.argv[1:]) + ["serve"])

    from .app import Nexus

    if cmd == "app":
        from .launch import open_window, running

        url = f"http://127.0.0.1:{a.port}/"
        if running(url):
            print(f"NEXUS is already running; opening it in its {open_window(url)}.", file=sys.stderr)
            return
        a.host, a.open, a.window = "127.0.0.1", False, True
        cmd = "serve"
    if cmd == "serve":
        import uvicorn

        from .server import create_app

        if a.host not in ("127.0.0.1", "localhost", "::1"):
            print("Listening beyond this computer. The API still needs the token (nexus token); put TLS in front if the network is not yours.", file=sys.stderr)
        app = create_app(a.home, host=a.host)
        nx = app.state.nexus
        if a.fixture:
            nx.registry.update("fixture", enabled=True)
            print("Test fixture enabled: answers are labelled '[Test fixture, not a model]'.", file=sys.stderr)
        url = f"http://{'127.0.0.1' if a.host in ('0.0.0.0', '::') else a.host}:{a.port}/"
        print(f"NEXUS {url}  (data in {nx.paths.home})", file=sys.stderr)
        if getattr(a, "window", False):
            from .launch import open_window

            threading.Timer(1.0, lambda: print(f"Opened in its {open_window(url)}.", file=sys.stderr)).start()
        elif a.open:
            threading.Timer(1.2, lambda: webbrowser.open(url)).start()
        uvicorn.run(app, host=a.host, port=a.port, log_level="warning")
    elif cmd == "token":
        from .config import Paths, api_token, default_home

        print(api_token(Paths(Path(a.home) if a.home else default_home()).ensure()))
    elif cmd == "doctor":
        nx = Nexus(a.home)
        web = Path(__file__).parent / "web"
        checks = {
            "data folder": str(nx.paths.home),
            "schema version": nx.db.val("SELECT MAX(version) FROM schema_migrations"),
            "secret store": nx.secrets.describe()["label"],
            "brain mesh": (web / "assets" / "brain.bin").exists(),
            "face mesh": (web / "assets" / "face.bin").exists(),
            "providers": {p["provider_id"]: p["status"] + (" (key set)" if p["has_key"] else "") for p in nx.registry.providers()},
            "usable models": len(nx.registry.usable()),
        }
        print(json.dumps(checks, indent=2))
        asyncio.run(nx.aclose())
    elif cmd == "backup":
        from . import ops

        nx = Nexus(a.home)
        print(json.dumps(ops.backup(nx.db, nx.paths.backups, nx.secrets, encrypt=not a.plain), indent=2))
    elif cmd == "migrate-mnemo":
        from .migrate import migrate

        nx = Nexus(a.home)
        print(json.dumps(migrate(nx.profile, a.path), indent=2))
        print("Everything imported is waiting in Profile > Review. Nothing was confirmed automatically.", file=sys.stderr)


if __name__ == "__main__":
    main()
