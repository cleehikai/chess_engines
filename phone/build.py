"""Build the phone page: every puzzle, playable with this PC switched off.

    python -m phone.build            # writes phone/dist/
    python -m http.server 8790 -d phone/dist    # try it locally

`phone/README.md` says how it is published and where progress is kept.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
from pathlib import Path

from variants import puzzles

HERE = Path(__file__).resolve().parent
SRC, DIST = HERE / "src", HERE / "dist"
THREECHECK = HERE.parent / "threecheck" / "data"


def records() -> list[dict]:
    db = sqlite3.connect(f"file:{puzzles.ATOMIC_DB}?mode=ro", uri=True)
    setups = {
        pid: [fen, uci]
        for pid, fen, uci in db.execute(
            "SELECT id, setup_fen, setup_uci FROM puzzles")
        if fen and uci
    }
    db.close()
    guessed = json.loads(
        (THREECHECK / "puzzle_ratings.json").read_text(encoding="utf-8"))["elo"]

    out = []
    for variant in ("atomic", "3check"):
        for p in puzzles.CORPUS.all(variant):
            elo = p.elo if variant == "atomic" else guessed.get(p.id)
            if elo is None:
                continue
            out.append({
                "v": variant, "id": p.id, "fen": p.fen, "lines": p.lines,
                "elo": round(elo), "themes": p.themes, "setup": setups.get(p.id),
            })
    return out


def main() -> None:
    found = records()
    shutil.rmtree(DIST, ignore_errors=True)
    shutil.copytree(SRC, DIST)
    lines = ",\n".join(json.dumps(r, separators=(",", ":")) for r in found)
    (DIST / "puzzles.json").write_text(f"[\n{lines}\n]\n", encoding="utf-8")
    files = sorted(p for p in DIST.rglob("*") if p.is_file() and p.name != "sw.js")
    digest = hashlib.sha256()
    for path in files:
        digest.update(path.read_bytes())
    names = [p.relative_to(DIST).as_posix() for p in files if p.suffix != ".md"]
    worker = DIST / "sw.js"
    worker.write_text(
        worker.read_text(encoding="utf-8")
        .replace("__VERSION__", digest.hexdigest()[:12])
        .replace("[/* files */]", json.dumps(["./", *names])),
        encoding="utf-8")
    print(f"{len(found)} puzzles -> {DIST}")


if __name__ == "__main__":
    main()
