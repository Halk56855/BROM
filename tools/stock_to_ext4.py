#!/usr/bin/env python3
"""Convert stock super.img partitions to raw ext4 images without modifying ROM."""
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
A04_SUPER_GROUP_LIMIT = 7_025_459_200
ALIGNMENT = 1_048_576


def log(msg: str) -> None:
    print(f"[stock2ext4] {msg}", flush=True)


def die(msg: str) -> None:
    print(f"[stock2ext4] ERROR: {msg}", file=sys.stderr, flush=True)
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


def ensure_product_contexts(tree: Path) -> None:
    ctx_path = tree / "product/etc/selinux/product_file_contexts"
    plat_ctx = tree / "system/system/etc/selinux/plat_file_contexts"
    if (tree / "product").is_dir() and not ctx_path.is_file():
        ctx_path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["/product(/.*)?              u:object_r:product_file:s0"]
        if plat_ctx.is_file():
            for raw in plat_ctx.read_text(errors="replace").splitlines():
                s = raw.strip()
                if s and not s.startswith("#") and s.startswith("/product"):
                    lines.append(raw)
        ctx_path.write_text("\n".join(lines) + "\n")
        log(f"generated fallback {ctx_path}")


def ensure_fs_configs(tree: Path) -> None:
    cfg_dir = tree / "config"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    for part in PARTS:
        part_dir = tree / part
        cfg_file = cfg_dir / f"{part}_fs_config"
        if not part_dir.is_dir() or cfg_file.is_file():
            continue

        lines = [f"{part} 0 0 0755"]
        for root, dirs, files in os.walk(part_dir, followlinks=False):
            root_path = Path(root)
            for name in sorted(dirs + files):
                p = root_path / name
                rel = p.relative_to(part_dir).as_posix()
                entry_path = f"{part}/{rel}" if rel != "." else part
                try:
                    st = p.lstat()
                except OSError:
                    continue
                uid = st.st_uid
                gid = st.st_gid
                mode = stat.S_IMODE(st.st_mode)
                lines.append(f"{entry_path} {uid} {gid} {mode:04o}")

        cfg_file.write_text("\n".join(lines) + "\n")
        log(f"generated fallback {cfg_file}")


def main() -> None:
    ap = argparse.ArgumentParser(description="Convert stock super.img to ext4 without modifying ROM")
    ap.add_argument("--super", type=Path, default=ROOT / "stock/target/a04/super.img")
    ap.add_argument("--work", type=Path, default=ROOT / "tmp/stock_ext4")
    ap.add_argument("--out", type=Path, default=ROOT / "out/stock_ext4")
    ap.add_argument("--clean", action="store_true")
    args = ap.parse_args()

    if not args.super.is_file():
        die(f"super.img not found: {args.super}")

    imgkit = ROOT / "bin/imgkit"
    builder = ROOT / "tools/build_images.py"
    if not imgkit.is_file():
        die(f"imgkit not found: {imgkit}")
    if not builder.is_file():
        die(f"build_images.py not found: {builder}")

    if args.clean and args.work.exists():
        shutil.rmtree(args.work)

    unpacked = args.work / "unpacked"
    staged = args.work / "staged"
    images_out = args.out / "images"

    for d in (unpacked, staged, images_out):
        if d.exists():
            shutil.rmtree(d)
        d.mkdir(parents=True)

    # 1. Unpack stock super.img and partition images without altering contents
    run([imgkit, "unpack", "-i", args.super, "-o", unpacked, "-c", "-l", "0"])
    for part in PARTS:
        part_img = unpacked / f"{part}.img"
        if part_img.is_file():
            run([imgkit, "unpack", "-i", part_img, "-o", unpacked / part, "-c", "-l", "0"])
            part_img.unlink()

    # 2. Stage unmodified partition trees and original config/contexts
    for part in PARTS:
        src = unpacked / part
        if (src / part).is_dir():
            src = src / part
        if not src.is_dir():
            die(f"missing unpacked partition directory: {part}")
        shutil.copytree(src, staged / part, symlinks=True)

    for cfg_candidate in (
        ROOT / "stock/target/a04/config",
        unpacked / "config",
    ):
        if cfg_candidate.is_dir():
            shutil.copytree(cfg_candidate, staged / "config", symlinks=True)
            break

    ensure_product_contexts(staged)
    ensure_fs_configs(staged)

    # 3. Build raw ext4 images under fakeroot with zero ROM edits
    if os.environ.get("FAKEROOTKEY"):
        run([sys.executable, builder, staged, images_out])
    else:
        run(["fakeroot", sys.executable, builder, staged, images_out])

    # 4. Compute aligned total against A04 super group limit and write md5sums
    sums = []
    total_aligned = 0
    for part in PARTS:
        img_file = images_out / f"{part}.img"
        if img_file.is_file():
            sz = img_file.stat().st_size
            aligned = ((sz + ALIGNMENT - 1) // ALIGNMENT) * ALIGNMENT
            total_aligned += aligned
            sums.append(f"{md5(img_file)}  images/{part}.img")

    (args.out / "md5sums.txt").write_text("\n".join(sums) + "\n")
    log(f"done: ext4 images in {images_out}")
    log(f"aligned total: {total_aligned:,} / A04 super group limit: {A04_SUPER_GROUP_LIMIT:,}")
    if total_aligned > A04_SUPER_GROUP_LIMIT:
        die(f"aligned total exceeds A04 super group limit by {total_aligned - A04_SUPER_GROUP_LIMIT:,} bytes")


if __name__ == "__main__":
    main()
