"""Installed commands, shielded from packages that PYTHONPATH (for example ROS) injects."""

import os
import sys


def _run(module: str) -> int:
    if os.environ.get("PYTHONPATH"):
        # -I ignores PYTHONPATH and the current folder
        os.execv(sys.executable, [sys.executable, "-I", "-m", module, *sys.argv[1:]])
    if module.endswith("cli"):
        from literature_review.cli import main
    else:
        from literature_review.app import main
    return main()


def cli() -> int:
    """Run the command line tool."""
    return _run("literature_review.cli")


def app() -> int:
    """Open the desktop window."""
    return _run("literature_review.app")
