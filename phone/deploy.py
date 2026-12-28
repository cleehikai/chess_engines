"""Publish phone/dist/ to GitHub Pages: python -m phone.deploy

The built files go to the `gh-pages` branch, on their own. The working tree,
the current branch and the index are not touched.
"""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from phone import build

ROOT = Path(__file__).resolve().parent.parent
BRANCH = "refs/heads/gh-pages"


def git(*args: str, **env: str) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, env={**os.environ, **env},
                          check=True, capture_output=True, text=True).stdout.strip()


def main() -> None:
    build.main()
    (build.DIST / ".nojekyll").touch()
    live = git("ls-remote", "origin", BRANCH).split()
    if live:
        git("fetch", "origin", BRANCH)
    with tempfile.TemporaryDirectory() as tmp:
        env = {"GIT_INDEX_FILE": str(Path(tmp) / "index"),
               "GIT_WORK_TREE": str(build.DIST), "GIT_DIR": str(ROOT / ".git")}
        subprocess.run(["git", "add", "-A", "-f", "."], cwd=build.DIST,
                       env={**os.environ, **env}, check=True, capture_output=True)
        tree = git("write-tree", **env)
    parent = ["-p", live[0]] if live else []
    commit = git("commit-tree", tree, *parent, "-m", "Publish the phone puzzles")
    git("push", "origin", f"{commit}:{BRANCH}")
    print(f"pushed {commit[:9]} to gh-pages")


if __name__ == "__main__":
    main()
