#!/usr/bin/env python3
"""Forwarding entrypoint for scripts/plot_cycles.py."""
from pathlib import Path
import runpy
import sys

ROOT_SCRIPT = Path(__file__).resolve().parent.parent / "plot_cycles.py"
if __name__ == "__main__":
    runpy.run_path(str(ROOT_SCRIPT), run_name="__main__")
    sys.exit(0)
