"""Fetch the engines, nets and games the strength work needs, and prove they run.

    python -m lab.setup_engines

Safe to re-run: files that already match their SHA-256 are kept. Versions are
pinned so that two machines measure the same thing; when a newer champion is
released, change the pins here and re-run `lab.baseline`.
"""

from __future__ import annotations

import hashlib
import os
import platform
import shutil
import subprocess
import sys
import urllib.request
import zipfile

import chess
import chess.variant

from . import config, setup_deps

ENGINES = config.BIN / "engines"
DUMP = config.DATA / "dumps" / "lichess_db_atomic_rated_2026-10.pgn.zst"

VARI_ZIP = ENGINES / "varifish-0.10.0.zip"
VARIFISH = ENGINES / "varifish-0.10.0.exe"
VARI_NET = config.DATA / "atomic-73d9477660ed.nnue"
ASF = ENGINES / "atomic-stockfish-7576e7e5.exe"  # November net is embedded

# Centipawn -> win% slope, so scores compare across engines (lab.horizon scale).
VARI_K = 0.002049

_V = "https://github.com/aiorla/varifish/releases/download"
_A = "https://github.com/Belzedar94/Atomic-Stockfish/releases/download"
FILES = [
    (VARI_ZIP, f"{_V}/v0.10.0/varifish-v0.10.0-windows-x86-64.zip",
     "23ebb4f84f013746147c25a1610072263f0e28f22fb532a1b2790cb8f305a5c2"),
    (VARI_NET, f"{_V}/networks/atomic-73d9477660ed.nnue",
     "73d9477660ede7cd044db5db80c4bfed935c9933e8f188613e8afb5c2c7c1f84"),
    (ASF, f"{_A}/rolling-main/atomic-stockfish-windows-x86-64-bmi2.exe",
     "88375bbf7d9180de41213ace4d1691835a23235cb3ef868fbb8685ef2dea1d47"),
    (DUMP, "https://database.lichess.org/atomic/lichess_db_atomic_rated_2026-10.pgn.zst",
     "21f2ade0428eb15f43903a622e69fb91fed5329754a986bb494c8d244b575d52"),
]


def sha256(path) -> str:
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


def fetch(dest, url, digest) -> None:
    if dest.exists() and sha256(dest) == digest:
        print(f"  ok      {dest.name}")
        return
    print(f"  fetch   {dest.name}", flush=True)
    dest.parent.mkdir(parents=True, exist_ok=True)
    part = dest.with_name(dest.name + ".part")
    request = urllib.request.Request(url, headers={"User-Agent": "atomic-lab"})
    with urllib.request.urlopen(request, timeout=60) as src, open(part, "wb") as out:
        shutil.copyfileobj(src, out)
    got = sha256(part)
    if got != digest:
        part.unlink()
        raise RuntimeError(
            f"{dest.name}: checksum {got[:12]} is not the pinned {digest[:12]}. "
            "Atomic-Stockfish's rolling-main build is replaced on every merge, so a "
            "mismatch there means a newer build: check its release page, then update the pin."
        )
    part.replace(dest)


def engines() -> dict[str, tuple[str, str | None]]:
    """name -> (executable, net or None when embedded)."""
    return {
        "fairy": (str(config.FSF_EXE), str(config.FSF_NNUE)),
        "varifish": (str(VARIFISH), str(VARI_NET)),
        "asf": (str(ASF), None),
    }


def report_machine() -> None:
    print(f"\nmachine: {platform.processor()}, {os.cpu_count()} threads, "
          f"{shutil.disk_usage(config.ROOT).free / 1e9:.0f} GB free disk")
    smi = shutil.which("nvidia-smi")
    if smi:
        query = "--query-gpu=name,memory.total,memory.free,driver_version"
        print("gpu:    ", subprocess.run([smi, query, "--format=csv,noheader"],
                                         capture_output=True, text=True).stdout.strip())
    else:
        print("gpu:     no NVIDIA driver found (needed for training, not for the baseline)")


def main() -> int:
    if sys.platform != "win32":
        sys.exit("The pinned engine builds are for Windows x86-64; run this outside WSL.")
    setup_deps.main()
    print("\nChampions and games:")
    for item in FILES:
        fetch(*item)
    # Always unpacked from the verified zip, so a damaged exe cannot linger.
    with zipfile.ZipFile(VARI_ZIP) as zf:
        name = next(n for n in zf.namelist() if n.endswith("/varifish.exe"))
        VARIFISH.write_bytes(zf.read(name))

    from . import horizon

    print("\nSmoke test, 1,000,000 nodes from the start position:")
    for name, (exe, net) in engines().items():
        engine = horizon.open_uci(exe, net)
        label = engine.id.get("name")
        try:
            info = engine.analyse(chess.variant.AtomicBoard(), chess.engine.Limit(nodes=1_000_000))
        finally:
            engine.quit()
        print(f"  {name:<9} {info['score'].white()}  depth {info['depth']}  "
              f"{info['nodes'] / info['time'] / 1e6:.2f} Mnps  {label}")
    report_machine()
    return 0


if __name__ == "__main__":
    sys.exit(main())
