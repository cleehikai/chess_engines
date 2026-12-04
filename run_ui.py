"""Run the local chess-variant hub.

    python run_ui.py                     # 3-Check first, toggle to Atomic
    python run_ui.py --variant atomic    # Atomic first
    python run_ui.py --port 8780 --no-browser

The UI is one page. The variant toggle in the header switches between the
atomic engine/trainer and the 3-check engine/trainer without restarting the
server; the default is only which tab you land on.
"""

from __future__ import annotations

import argparse

from variants import server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the chess variant hub.")
    parser.add_argument("--variant", choices=sorted(server.VARIANTS), default="3check")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8780)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    raise SystemExit(
        server.serve(
            host=args.host,
            port=args.port,
            open_browser=not args.no_browser,
            variant=args.variant,
        )
    )


if __name__ == "__main__":
    main()

