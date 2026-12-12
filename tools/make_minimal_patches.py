#!/usr/bin/env python3
"""Convert patches/tree into minimal patches/files + patches/edits (no duplicate blobs).

For every file in patches/tree:
  * identical to the stock baseline -> dropped
  * text and a small unified diff exists -> patches/edits/<rel>.patch
  * otherwise (binaries, big text changes) -> patches/files/<rel>

Usage: python3 tools/make_minimal_patches.py [--stock <dir>] [--tree <dir>] [--max-ratio <float>]
"""
from pathlib import Path
import argparse
import hashlib
import os
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TREE = ROOT / "patches/tree"
DEFAULT_FILES = ROOT / "patches/files"
DEFAULT_EDITS = ROOT / "patches/edits"
DEFAULT_STOCK = Path(os.environ.get("BROM_STOCK_DIR", ROOT / "tmp/stock"))
MAX_PATCH_RATIO = 0.35


def log(msg: str) -> None:
    print(f"[minimal] {msg}", flush=True)


def md5(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def base_for(rel: Path, stock_root: Path) -> Path | None:
    if not rel.parts:
        return None
    part = rel.parts[0]
    rest = Path(*rel.parts[1:])

    candidates = [
        stock_root / rel,
        stock_root / part / rest,
        stock_root / part / part / rest,
    ]
    for target_dir in (stock_root / "target").glob("*") if (stock_root / "target").is_dir() else []:
        candidates.extend([
            target_dir / rel,
            target_dir / part / rest,
            target_dir / part / part / rest,
        ])

    for cand in candidates:
        if cand.is_file() or cand.is_symlink():
            return cand
    return None


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", type=Path, default=DEFAULT_TREE, help="source patches/tree directory")
    parser.add_argument("--files", type=Path, default=DEFAULT_FILES, help="output patches/files directory")
    parser.add_argument("--edits", type=Path, default=DEFAULT_EDITS, help="output patches/edits directory")
    parser.add_argument("--stock", type=Path, default=DEFAULT_STOCK, help="stock baseline directory")
    parser.add_argument("--max-ratio", type=float, default=MAX_PATCH_RATIO, help="max patch-to-file size ratio")
    args = parser.parse_args()

    tree_dir = args.tree.resolve()
    files_dir = args.files.resolve()
    edits_dir = args.edits.resolve()
    stock_dir = args.stock.resolve()

    if not tree_dir.is_dir():
        sys.exit(f"tree missing: {tree_dir}")

    for d in (files_dir, edits_dir):
        if d.exists():
            shutil.rmtree(d)
    files_dir.mkdir(parents=True)
    edits_dir.mkdir(parents=True)

    dropped = kept = edits = 0
    all_files = [p for p in sorted(tree_dir.rglob("*")) if p.is_file() and not p.is_symlink()]
    total_files = len(all_files)

    for idx, p in enumerate(all_files, 1):
        if idx % 500 == 0:
            print(f"[minimal] [{idx}/{total_files}]", flush=True)

        rel = p.relative_to(tree_dir)
        base = base_for(rel, stock_dir)
        if base is None:
            dst = files_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dst)
            kept += 1
            continue

        try:
            if p.stat().st_size == base.stat().st_size and md5(p) == md5(base):
                dropped += 1
                continue
        except OSError:
            pass

        sample = p.read_bytes()[:4096]
        is_text = b"\x00" not in sample
        if is_text:
            try:
                diff = subprocess.run(
                    ["diff", "-u", str(base), str(p)],
                    capture_output=True,
                    text=True,
                ).stdout
            except Exception:
                diff = ""

            if diff and len(diff) < max(1024, int(p.stat().st_size * args.max_ratio)):
                dst = edits_dir / (str(rel) + ".patch")
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.write_text(diff)
                edits += 1
                continue

        dst = files_dir / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, dst)
        kept += 1

    overlay_dels = ROOT / "patches/overlay_deletions.txt"
    if overlay_dels.is_file():
        shutil.copy2(overlay_dels, ROOT / "patches/tree_deletions.txt")

    files_size_mb = sum(f.stat().st_size for f in files_dir.rglob("*") if f.is_file()) / 1e6
    log(f"dropped(identical)={dropped} edits={edits} files={kept}")
    log(f"files size={files_size_mb:.1f} MB")


if __name__ == "__main__":
    main()
