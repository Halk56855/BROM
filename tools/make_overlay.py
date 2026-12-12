#!/usr/bin/env python3
"""Generate the BROM stock overlay patch set from a known-good reference tree.

Compares a reference tree against a stock baseline and writes:

    patches/overlay.tar.zst       files added or modified in the reference tree
    patches/overlay_deletions.txt paths removed relative to the stock baseline
    patches/overlay_manifest.txt  human readable summary

Usage:
    python3 tools/make_overlay.py <reference-tree> [--stock <dir>]
"""
from pathlib import Path
import argparse
import hashlib
import os
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TMP = ROOT / "tmp"
PATCH = ROOT / "patches"
DEFAULT_STOCK = Path(os.environ.get("BROM_STOCK_DIR", TMP / "stock"))
PARTS = ("system", "system_ext", "product", "vendor", "odm")


def digest(path: Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def same(ref: Path, base: Path) -> bool:
    if ref.is_symlink() or base.is_symlink():
        return ref.is_symlink() and base.is_symlink() and os.readlink(ref) == os.readlink(base)
    if ref.stat().st_size != base.stat().st_size:
        return False
    return digest(ref) == digest(base)


def resolve_stock_part(stock_root: Path, part: str) -> Path | None:
    candidates = [
        stock_root / part,
        stock_root / part / part,
    ]
    target_root = stock_root / "target"
    if target_root.is_dir():
        for dev_dir in sorted(target_root.iterdir()):
            if dev_dir.is_dir():
                candidates.extend([
                    dev_dir / part,
                    dev_dir / part / part,
                ])
    for cand in candidates:
        if cand.is_dir():
            return cand.resolve()
    return None


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("reference_tree", help="known-good reference tree directory")
    parser.add_argument("--stock", type=Path, default=DEFAULT_STOCK, help="stock baseline directory")
    args = parser.parse_args()

    ref_root = Path(args.reference_tree).resolve()
    if not ref_root.is_dir():
        raise SystemExit(f"reference tree not found: {ref_root}")

    stock_root = args.stock.resolve()
    baseline: dict[str, Path] = {}
    for part in PARTS:
        resolved = resolve_stock_part(stock_root, part)
        if resolved is None:
            raise SystemExit(
                f"missing stock baseline for {part} under: {stock_root}\n"
                "Prepare the stock partition directories before generating the overlay."
            )
        baseline[part] = resolved

    PATCH.mkdir(parents=True, exist_ok=True)

    added, changed, deleted = [], [], []

    for part, base_root in baseline.items():
        ref_root_part = ref_root / part
        if not ref_root_part.is_dir():
            raise SystemExit(f"reference tree has no {part}/")

        for dirpath, _, filenames in os.walk(ref_root_part):
            rel_dir = Path(dirpath).relative_to(ref_root_part)
            base_dir = base_root / rel_dir
            for name in filenames:
                ref = Path(dirpath) / name
                base = base_dir / name
                rel = Path(part) / rel_dir / name
                if not base.exists() and not base.is_symlink():
                    added.append(rel)
                elif base.is_dir():
                    changed.append(rel)
                elif not same(ref, base):
                    changed.append(rel)

        for dirpath, _, filenames in os.walk(base_root):
            rel_dir = Path(dirpath).relative_to(base_root)
            for name in filenames:
                base = Path(dirpath) / name
                ref = ref_root_part / rel_dir / name
                if not ref.exists() and not ref.is_symlink():
                    deleted.append(str(Path(part) / rel_dir / name))

    with tempfile.NamedTemporaryFile("w", delete=False) as listing:
        for rel in sorted(set(added) | set(changed)):
            listing.write(str(rel) + "\n")
        listing_path = listing.name

    overlay = PATCH / "overlay.tar.zst"
    if overlay.exists():
        overlay.unlink()
    subprocess.run(
        ["tar", "--zstd", "-cf", str(overlay), "-C", str(ref_root), "--files-from", listing_path],
        check=True,
    )
    os.unlink(listing_path)

    (PATCH / "overlay_deletions.txt").write_text(
        "# paths removed relative to stock baseline\n"
        + "\n".join(sorted(set(deleted))) + "\n"
    )

    manifest = [
        f"reference : {ref_root}",
        f"stock     : {stock_root}",
        f"added     : {len(set(added))}",
        f"changed   : {len(set(changed))}",
        f"deleted   : {len(set(deleted))}",
        f"overlay   : {overlay} ({overlay.stat().st_size / 1e6:.1f} MB)",
        "",
        "Patch categories covered by this overlay:",
        "  - device identity (a04 / SM-A045F / a04xx)",
        "  - framework, media, and partition files customized for stock",
        "  - binary fixes: vold, libgui.so, SamsungCamera, media codecs",
        "  - SELinux policy (plat_sepolicy.cil, file_contexts)",
        "  - init.rc / vendor USB rc / boot hooks",
        "  - apps + native libs (+ libmidas stub)",
        "  - debloat, credits, and BROM properties",
    ]
    (PATCH / "overlay_manifest.txt").write_text("\n".join(manifest) + "\n")
    print("\n".join(manifest))


if __name__ == "__main__":
    main()
