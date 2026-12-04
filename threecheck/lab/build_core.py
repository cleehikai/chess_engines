"""Build the Rust core and install it into this Python.

    python -m lab.build_core

Requires a Rust toolchain (`winget install Rustlang.Rustup` on Windows).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

from . import config

CORE = config.ROOT / "core"
WHEELS = CORE / "target" / "wheels"


def _in_virtualenv() -> bool:
    """`maturin develop` only works inside a venv/conda env; on a global Python
    build a wheel and pip-install it instead, which works everywhere."""
    prefix = os.environ.get("VIRTUAL_ENV") or os.environ.get("CONDA_PREFIX")
    if not prefix:
        return False
    try:
        Path(sys.executable).resolve().relative_to(Path(prefix).resolve())
    except ValueError:
        return False
    return True


def _ensure_cargo_on_path() -> bool:
    if shutil.which("cargo"):
        return True
    cargo_bin = Path.home() / ".cargo" / "bin"
    if (cargo_bin / "cargo.exe").exists() or (cargo_bin / "cargo").exists():
        os.environ["PATH"] = f"{cargo_bin}{os.pathsep}{os.environ['PATH']}"
        return True
    return False


def main() -> int:
    if not _ensure_cargo_on_path():
        print(
            "cargo not found.\n"
            "  Install Rust:  winget install Rustlang.Rustup\n"
            "  then restart the shell and re-run this command."
        )
        return 1
    try:
        import maturin  # noqa: F401
    except ImportError:
        print("installing maturin...")
        subprocess.check_call([sys.executable, "-m", "pip", "install", "maturin"])

    print(f"building {CORE} ...")
    if _in_virtualenv():
        subprocess.check_call(
            [sys.executable, "-m", "maturin", "develop", "--release"], cwd=CORE
        )
    else:
        for stale in WHEELS.glob("threecheck_core-*.whl"):
            stale.unlink()
        subprocess.check_call(
            [sys.executable, "-m", "maturin", "build", "--release",
             "--interpreter", sys.executable],
            cwd=CORE,
        )
        wheels = sorted(WHEELS.glob("threecheck_core-*.whl"))
        if not wheels:
            print(f"build succeeded but no wheel appeared in {WHEELS}")
            return 1
        print(f"\ninstalling {wheels[-1].name} ...")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--force-reinstall",
             "--no-deps", "--quiet", str(wheels[-1])]
        )

    import threecheck_core

    board = threecheck_core.Board()
    print(f"\nok: {board!r}")
    print(f"    {len(board.legal_moves())} legal moves from startpos")
    print(f"    perft(4) = {threecheck_core.perft(threecheck_core.STARTPOS, 4):,}")
    print("\nnow verify against Fairy-Stockfish:")
    print("    python -m lab.perft --backend rust --max-depth 5")
    return 0


if __name__ == "__main__":
    sys.exit(main())
