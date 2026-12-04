"""Start the existing atomic trainer as an in-process side server.

The atomic trainer already owns the games, review, openings, traps and
repertoire logic; re-implementing it in the hub would be a worse copy. It runs
on its own loopback port and the hub embeds it in the Trainer tab. That keeps
the full atomic toolset available without making the hub know its schema.

The same pattern is used for the 3-Check trainer (`variants.trainer3`).
"""

from __future__ import annotations

import socket
import sys
import threading
import time
import urllib.request
import atexit
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ATOMIC = ROOT / "atomic"

_lock = threading.Lock()
_url: str | None = None
_started = False
_module = None


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait(url: str, attempts: int = 80) -> bool:
    for _ in range(attempts):
        try:
            with urllib.request.urlopen(url, timeout=0.5):
                return True
        except Exception:
            time.sleep(0.1)
    return False


def start() -> str | None:
    """Start the atomic trainer on a free loopback port; return its URL."""
    global _url, _started
    with _lock:
        if _url:
            return _url
        if _started:
            return None
        _started = True
        if not (ATOMIC / "data" / "trainer.sqlite").exists():
            return None
        if str(ATOMIC) not in sys.path:
            sys.path.insert(0, str(ATOMIC))
        try:
            import trainer.server as trainer_server
        except Exception:
            _started = False
            return None
        global _module
        _module = trainer_server

        port = _free_port()

        def run() -> None:
            try:
                trainer_server.serve(host="127.0.0.1", port=port, open_browser=False)
            except Exception:
                pass

        threading.Thread(target=run, name="atomic-trainer", daemon=True).start()
        url = f"http://127.0.0.1:{port}/"
        # Probe the page, not `/api/summary`: the atomic summary walks the
        # whole trainer database and can take ~30s on a large one, while the
        # HTML is served immediately. The page then loads its own data.
        if _wait(url, attempts=120):
            _url = url
        else:
            # The socket is up but slow to answer. Return it anyway; the
            # iframe shows its own loading state and a reload retries.
            _url = url
        return _url


@atexit.register
def _close() -> None:
    if _module is None:
        return
    try:
        _module.analysis.LIVE.close()
    except Exception:
        pass
    try:
        _module.Handler.api.fsf.close()
    except Exception:
        pass
