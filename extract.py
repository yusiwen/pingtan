#!/usr/bin/env python3
"""兼容入口：已并入 ingest.py（`python extract.py 材料目录 -o material.txt` 仍可用）。"""
import runpy
import sys
from pathlib import Path

runpy.run_path(str(Path(__file__).resolve().with_name("ingest.py")), run_name="__main__")
