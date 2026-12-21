"""The per-session WebView2 profile folder of the GUI window (#146 final P2, privacy).

pywebview runs the window in private mode with a temporary WebView2 user data folder below
the system temp folder (inside the user's home). WebView2 itself writes files there, e.g.
``EBWebView/Default/favorites_diagnostic.log``, whose text names that folder in plain form.
pywebview tries to delete the folder when the window closes, but the browser process can
still hold its files at that moment; the folder (and the home path inside it) then stays.

This module owns that folder instead of pywebview's anonymous one: it creates a fresh,
empty folder for this window only, hands it to pywebview as ``storage_path`` (private mode
is unchanged) and removes exactly that folder, with a few short retries, after the window
and the server have stopped. It never looks at, or removes, any other folder: leftovers of
earlier sessions and every log of the app stay untouched.
"""

from __future__ import annotations

import os
import shutil
import tempfile
import time
from collections.abc import Callable
from pathlib import Path

PREFIX = "utteran-webview-"
ATTEMPTS = 10
DELAY_SECONDS = 0.5


def create() -> Path | None:
    """A new, empty profile folder for this window (Windows only; elsewhere None)."""
    if os.name != "nt":
        return None
    try:
        return Path(tempfile.mkdtemp(prefix=PREFIX))
    except OSError:
        return None


def remove(
    folder: Path,
    *,
    attempts: int = ATTEMPTS,
    delay: float = DELAY_SECONDS,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Remove ``folder`` (the one :func:`create` returned) and report whether it is gone.

    Only a folder with this module's prefix directly below the temp folder is touched; a
    locked file is retried ``attempts`` times. False means the folder is still there (the
    browser process outlived the window); nothing else is attempted.
    """
    try:
        expected = Path(tempfile.gettempdir()).resolve()
        if folder.parent.resolve() != expected or not folder.name.startswith(PREFIX):
            return False
    except OSError:
        return False
    for attempt in range(attempts):
        if not os.path.lexists(folder):
            return True
        try:
            shutil.rmtree(folder)
            return True
        except FileNotFoundError:
            return True
        except OSError:
            if attempt + 1 < attempts:
                sleep(delay)
    return not os.path.lexists(folder)
