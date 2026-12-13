#!/usr/bin/env python3
"""Pack ext4 partition images into a single super.img for Galaxy A04 (SM-A045F)."""
from pathlib import Path
import argparse
import shutil
import subprocess
import sys

PARTS = ("system", "system_ext", "product", "vendor", "odm")
GROUP_LIMIT = 7_025_459_200
ALIGNMENT = 1_048_576
BLOCK_SIZE = 4096


def align_up(size: int, alignment: int = ALIGNMENT) -> int:
    return ((size + alignment - 1) // alignment) * alignment


def find_lpmake() -> str:
    root = Path(__file__).resolve().parents[1]
    candidates = [
        root / "bin/lpmake",
        Path("/usr/bin/lpmake"),
        Path("/usr/local/bin/lpmake"),
    ]
    for c in candidates:
        if c.is_file() and os.access(c, os.X_OK):
            return str(c)
    found = shutil.which("lpmake")
    if found:
        return found
    raise SystemExit("ERROR: lpmake not found in bin/ or PATH")


def main() -> None:
    import os

    ap = argparse.ArgumentParser(description="Pack ext4 images into super.img")
    ap.add_argument("--images-dir", type=Path, required=True, help="Directory containing *.img")
    ap.add_argument("--output", type=Path, required=True, help="Output super.img path")
    ap.add_argument("--device-size", type=int, default=7_516_192_768, help="Super partition device size in bytes")
    ap.add_argument("--group-name", type=str, default="main", help="Dynamic partition group name")
    ap.add_argument("--metadata-size", type=int, default=65536)
    ap.add_argument("--metadata-slots", type=int, default=2)
    ap.add_argument("--sparse", action="store_true", help="Output Android sparse image")
    args = ap.parse_args()

    lpmake_bin = find_lpmake()
    args.output.parent.mkdir(parents=True, exist_ok=True)

    part_sizes: dict[str, int] = {}
    part_files: dict[str, Path] = {}
    aligned_sum = 0

    for part in PARTS:
        img = args.images_dir / f"{part}.img"
        if not img.is_file():
            raise SystemExit(f"ERROR: missing partition image: {img}")
        sz = img.stat().st_size
        al = align_up(sz, ALIGNMENT)
        part_sizes[part] = al
        part_files[part] = img
        aligned_sum += al

    print(f"[super] aligned partitions sum: {aligned_sum:,} / group limit: {GROUP_LIMIT:,}")
    if aligned_sum > GROUP_LIMIT:
        raise SystemExit(f"ERROR: partitions exceed group limit by {aligned_sum - GROUP_LIMIT:,} bytes")

    cmd = [
        lpmake_bin,
        "--metadata-size", str(args.metadata_size),
        "--metadata-slots", str(args.metadata_slots),
        "--device-size", str(args.device_size),
        "--alignment", str(ALIGNMENT),
        "--block-size", str(BLOCK_SIZE),
        "--group", f"{args.group_name}:{GROUP_LIMIT}",
        "-o", str(args.output),
    ]
    if args.sparse:
        cmd.append("--sparse")

    for part in PARTS:
        cmd += ["-p", f"{part}:readonly:{part_sizes[part]}:{args.group_name}"]
        cmd += ["-i", f"{part}={part_files[part]}"]

    print("[super] running:", " ".join(cmd))
    subprocess.run(cmd, check=True)
    print(f"[super] packed successfully: {args.output} ({args.output.stat().st_size:,} bytes)")


if __name__ == "__main__":
    main()
