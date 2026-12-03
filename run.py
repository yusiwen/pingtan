#!/usr/bin/env python3
"""Legacy entry point: same as `slidecast.py run ...` (`python run.py <input>` still works)."""
import runpy
import sys
from pathlib import Path

sys.argv = [sys.argv[0], "run"] + sys.argv[1:]
runpy.run_path(str(Path(__file__).resolve().with_name("slidecast.py")), run_name="__main__")
