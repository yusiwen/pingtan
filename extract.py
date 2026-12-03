#!/usr/bin/env python3
"""Legacy entry point: merged into ingest.py (`python extract.py materials -o material.txt` still works)."""
import runpy
import sys
from pathlib import Path

runpy.run_path(str(Path(__file__).resolve().with_name("ingest.py")), run_name="__main__")
