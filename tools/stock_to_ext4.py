#!/usr/bin/env python3
"""Convert Samsung Galaxy A04 (SM-A045F) stock super.img partitions to ext4."""
from pathlib import Path
import argparse
import hashlib
import os
import shutil
import stat
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
PARTS = ("system", "system_ext", "product", "vendor", "odm")
STOCK_SUPER_GROUP_LIMIT = 7_025_459_200
ALIGNMENT = 1_048_576


def log(msg: str) -> None:
    print(f"[stock-ext4] {msg}", flush=True)


def die(msg: str) -> None:
    print(f"[stock-ext4] ERROR: {msg}", file=sys.stderr, flush=True)
    sys.exit(1)


def run(cmd) -> None:
    log(" ".join(str(c) for c in cmd))
    subprocess.run([str(c) for c in cmd], check=True)


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(8 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def ensure
