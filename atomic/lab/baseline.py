"""The full champion baseline: matches, then weakness tests. Resumable.

    python -m lab.baseline            # everything
    python -m lab.baseline --quick    # a few minutes, proves the pipeline only

Each step writes results/baseline/<step>.txt and is skipped if that exists, so
an interrupted run continues where it stopped. Clock matches run one at a time
with nothing else; node-limited tests do not care about load.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time

from . import config
from . import setup_engines as se


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    p.add_argument("--quick", action="store_true")
    p.add_argument("--workers", type=int, default=max(2, min(8, (os.cpu_count() or 4) // 2 - 1)),
                   help="games or searches at once (default: about one per physical core)")
    args = p.parse_args()
    out = config.RESULTS / ("baseline-quick" if args.quick else "baseline")
    out.mkdir(parents=True, exist_ok=True)
    w = ["--workers", args.workers]
    engines = se.engines()
    missing = [x for exe, net in engines.values() for x in (exe, net) if x and not os.path.exists(x)]
    if missing or not se.DUMP.exists():
        sys.exit("Missing files: run `python -m lab.setup_engines` first.")

    def step(name, module, *cmd) -> str:
        path = out / f"{name}.txt"
        if path.exists():
            print(f"[{name}] already done")
        else:
            print(f"[{name}] running...", flush=True)
            start = time.time()
            run = subprocess.run([sys.executable, "-m", f"lab.{module}", *map(str, cmd)],
                                 cwd=config.ROOT, capture_output=True, text=True, encoding="utf-8")
            if run.returncode:
                sys.exit(f"[{name}] failed:\n{run.stdout}{run.stderr}")
            part = path.with_suffix(".part")
            part.write_text(run.stdout, encoding="utf-8")
            part.replace(path)
            print(f"[{name}] {(time.time() - start) / 60:.1f} min")
        text = path.read_text(encoding="utf-8")
        print(text)
        return text

    def side(flag, name):
        exe, net = engines[name]
        return [f"--{flag}", exe] + ([f"--{flag}-net", net] if net else [])

    def player(name):
        exe, net = engines[name]
        return ["--engine", exe, "--net", net or ""]

    pairs, tc = (4, "1+0.01") if args.quick else (200, "5+0.05")
    step("match-varifish-fairy", "duel", *side("a", "varifish"), *side("b", "fairy"),
         "--pairs", pairs, "--tc", tc, *w)
    step("match-varifish-asf", "duel", *side("a", "varifish"), *side("b", "asf"),
         "--pairs", pairs, "--tc", tc, "--seed", 2, *w)

    # Atomic-Stockfish grades both players, so neither marks its own work.
    n = 100 if args.quick else 1000
    scale = step("scale-asf", "horizon", "scale", *player("asf"), "--positions", n,
                 "--target", 30_000, *w)
    judge_k = re.search(r"--k ([0-9.]+)", scale).group(1)
    judge = ["--judge", engines["asf"][0], "--judge-k", judge_k]
    n, ref = (16, 100_000) if args.quick else (1000, 1_000_000)
    for name, k in (("fairy", None), ("varifish", se.VARI_K)):
        step(f"depth-{name}", "horizon", "depth", *player(name), *(["--k", k] if k else []),
             *judge, "--positions", n, "--reference", ref, *w,
             "--out", out / f"depth-{name}.json")
    n = 100 if args.quick else 4000
    step("blast-varifish", "horizon", "blast", *player("varifish"), "--k", se.VARI_K,
         "--positions", n, "--target", 60_000, *w, "--out", out / "blast-varifish.json")
    print(f"Done. Results in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
