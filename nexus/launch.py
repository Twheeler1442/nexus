"""Open NEXUS in its own window: a Chromium-family browser in app mode (no tabs, no address bar), else the default
browser. Used by `nexus app` and the launchers the install scripts create."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import urllib.request
import webbrowser
from pathlib import Path

CANDIDATES = {
    "darwin": [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
    ],
    "win32": [
        r"%PROGRAMFILES%\Google\Chrome\Application\chrome.exe",
        r"%PROGRAMFILES(X86)%\Google\Chrome\Application\chrome.exe",
        r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe",
        r"%PROGRAMFILES(X86)%\Microsoft\Edge\Application\msedge.exe",
        r"%PROGRAMFILES%\Microsoft\Edge\Application\msedge.exe",
    ],
    "linux": ["google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "brave-browser"],
}


def find_browser() -> str | None:
    key = "win32" if sys.platform.startswith("win") else "darwin" if sys.platform == "darwin" else "linux"
    for c in CANDIDATES[key]:
        path = os.path.expandvars(c)
        if os.path.isabs(path):
            if Path(path).exists():
                return path
        elif shutil.which(path):
            return shutil.which(path)
    return None


def running(url: str) -> bool:
    try:
        with urllib.request.urlopen(url + "api/health", timeout=0.8) as r:
            return r.status == 200
    except Exception:
        return False


def open_window(url: str, profile: Path | None = None, size: str = "1440,900") -> str:
    """profile: a folder of its own for this window, so a chat site stays signed in there between sessions and apart
    from your everyday browser. You sign in yourself, once; NEXUS never sees or stores the password."""
    exe = find_browser()
    if exe:
        args = [exe, f"--app={url}", f"--window-size={size}"]
        if profile is not None:
            profile.mkdir(parents=True, exist_ok=True)
            args += [f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check"]
        try:
            subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
            return f"app window ({Path(exe).stem}{', own sign-in' if profile else ''})"
        except OSError:
            pass
    webbrowser.open(url)
    return "default browser"
