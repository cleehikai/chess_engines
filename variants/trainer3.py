"""Start the 3-check trainer as an in-process side server.

Same pattern as `variants.atomic_trainer`: the trainer owns its SQLite schema,
routes and UI; the hub embeds it in the Trainer tab on a free loopback port.
"""

from __future__ import annotations

import socket
import threading
import time
import urllib.request

_lock = threading.Lock()
_url: str | None = None
_started = False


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
    global _url, _started
    with _lock:
        if _url:
            return _url
        if _started:
            return None
        _started = True
        try:
            from threecheck.trainer import server as trainer_server
        except Exception:
            _started = False
            return None
        port = _free_port()

        def run() -> None:
            try:
                trainer_server.serve(host="127.0.0.1", port=port, open_browser=False)
            except Exception:
                pass

        threading.Thread(target=run, name="threecheck-trainer", daemon=True).start()
        url = f"http://127.0.0.1:{port}/"
        if _wait(url, attempts=120):
            _url = url
        else:
            _url = url
        return _url
