#!/usr/bin/env python3
"""兼容入口：等价于 `slidecast.py run ...`（老的 `python run.py days/x` 仍然可用）。"""
import runpy
import sys
from pathlib import Path

sys.argv = [sys.argv[0], "run"] + sys.argv[1:]
runpy.run_path(str(Path(__file__).resolve().with_name("slidecast.py")), run_name="__main__")
