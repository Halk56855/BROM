#!/usr/bin/env python3
"""BROM ext4 image builder.

Turns a staged tree (system/, system_ext/, product/, vendor/, odm/ +
config/) into raw ext4 images, applying Android fs_config metadata and
SELinux file contexts.

Usage:
    fakeroot python3 tools/build_images.py <source-tree> <output-dir> [partitions...]

Run under fakeroot so UID/GID/capabilities match fs_config.
"""
from pathlib import Path
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import time

PARTS = ("system", "system_ext", "product", "vendor", "odm")
GROUP_LIMIT = 7_025_459_200   # A04 super group size
ALIGNMENT = 1_048_576
BLOCK_SIZE = 4096

SOURCE = Path(sys.argv[1]).resolve()
OUT = Path(sys.argv[2]).resolve()
selected = sys.argv[3:] or list(PARTS)
bad = [p for p in selected if p not in PARTS]
if bad:
    raise SystemExit(f"unknown partitions: {bad}")
OUT.mkdir(parents=True, exist_ok=True)

if not os.environ.get("FAKEROOTKEY"):
    raise SystemExit("Run this builder under fakeroot so image UID/GID/capabilities match fs_config")

MERGED_CONTEXTS = OUT / "merged_file_contexts"


def find_tool(name: str) -> str | None:
    for candidate in (
        Path(__file__).resolve().parents[1] / "bin" / name,
        Path("/usr/sbin") / name,
        Path("/sbin") / name,
        Path("/usr/bin") / name,
        Path("/bin") / name,
    ):
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return shutil.which(name)


def apply_fs_config(part: str, source: Path, config: Path) -> int:
    entries = 0
    for line in config.read_text(errors="replace").splitlines():
        fields = line.split()
        if len(fields) < 4:
            continue
        name = fields[0]
        if name == "/" or name in (part, part + "/"):
            rel = "."
        elif name.startswith(part + "/"):
            rel = name[len(part) + 1:].rstrip("/") or "."
        else:
            continue
        path = source if rel == "." else source / rel
        if not (path.exists() or path.is_symlink()):
            continue
        uid, gid, mode = int(fields[1]), int(fields[2]), int(fields[3], 8)
        os.chown(path, uid, gid, follow_symlinks=False)
        if not path.is_symlink():
            os.chmod(path, mode)
        for token in fields[4:]:
            match = re.fullmatch(r"capabilities=(0x[0-9a-fA-F]+|[0-9]+)", token)
            if match:
                caps = int(match.group(1), 0)
                value = struct.pack(
                    "<IIIII",
                    0x02000001,
                    caps & 0xFFFFFFFF,
                    0,
                    (caps >> 32) & 0xFFFFFFFF,
                    0,
                )
                os.setxattr(path, "security.capability", value, follow_symlinks=False)
        entries += 1
    return entries


def compute_ext4_size(source: Path) -> int:
    total_bytes = 0
    dir_count = 1
    file_count = 0

    for root, dirs, files in os.walk(source, followlinks=False):
        root_path = Path(root)
        for d in dirs:
            p = root_path / d
            if not p.is_symlink():
                dir_count += 1
        for f in files:
            p = root_path / f
            file_count += 1
            if p.is_symlink():
                total_bytes += BLOCK_SIZE
            else:
                try:
                    sz = p.lstat().st_size
                except OSError:
                    sz = 0
                aligned = ((sz + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE
                total_bytes += max(aligned, BLOCK_SIZE)

    # هامش مضبوط للـ metadata والـ journal والـ lost+found ضمن حد مجموعة super
    inode_overhead = (dir_count + file_count + 128) * 256
    raw_target = int((total_bytes + inode_overhead) * 1.04) + (6 * 1024 * 1024)
    min_size = 16 * 1024 * 1024
    size = max(raw_target, min_size)
    return ((size + BLOCK_SIZE - 1) // BLOCK_SIZE) * BLOCK_SIZE


def build_ext4_image(
    part: str,
    source: Path,
    image: Path,
    fs_config_file: Path,
    file_contexts_file: Path,
) -> None:
    size_bytes = compute_ext4_size(source)
    with image.open("wb") as f:
        f.truncate(size_bytes)

    mke2fs_bin = find_tool("mke2fs")
    if mke2fs_bin:
        cmd = [
            mke2fs_bin,
            "-t", "ext4",
            "-F",
            "-b", str(BLOCK_SIZE),
            "-L", part,
            "-d", str(source),
            str(image),
        ]
        subprocess.run(cmd, check=True)
    else:
        make_ext4fs_bin = find_tool("make_ext4fs")
        if not make_ext4fs_bin:
            raise SystemExit("Neither mke2fs nor make_ext4fs found")
        mount_point = "/" if part == "system" else f"/{part}"
        cmd = [
            make_ext4fs_bin,
            "-l", str(size_bytes),
            "-a", mount_point,
            "-S", str(file_contexts_file),
            "-C", str(fs_config_file),
            str(image),
            str(source),
        ]
        subprocess.run(cmd, check=True)

    e2fsck_bin = find_tool("e2fsck")
    if e2fsck_bin:
        subprocess.run([e2fsck_bin, "-fy", str(image)], check=True)


CONTEXT_SOURCES = {
    "system": SOURCE / "system/system/etc/selinux/plat_file_contexts",
    "system_ext": SOURCE / "system_ext/etc/selinux/system_ext_file_contexts",
    "product": SOURCE / "product/etc/selinux/product_file_contexts",
    "vendor": SOURCE / "vendor/etc/selinux/vendor_file_contexts",
}
missing = [str(p) for p in CONTEXT_SOURCES.values() if not p.is_file()]
if missing:
    raise SystemExit("missing file_contexts:\n  " + "\n  ".join(missing))

with MERGED_CONTEXTS.open("w") as out:
    for path in CONTEXT_SOURCES.values():
        out.write(path.read_text(errors="replace").rstrip("\n") + "\n")
print(
    f"merged file_contexts: {MERGED_CONTEXTS} "
    f"({sum(1 for _ in MERGED_CONTEXTS.open())} rules)",
    flush=True,
)

sizes = {}
print(f"[images] building {len(selected)} ext4 partition(s): {list(selected)}", flush=True)
t0 = time.time()

with tempfile.TemporaryDirectory(prefix="brom_ext4_") as tmp_root:
    tmp_path = Path(tmp_root)
    for idx, part in enumerate(selected, 1):
        print(f"[images] [{idx}/{len(selected)}] {part}", flush=True)
        src_orig = SOURCE / part
        config = SOURCE / "config" / f"{part}_fs_config"
        image = OUT / f"{part}.img"
        if not src_orig.is_dir() or not config.is_file():
            raise SystemExit(f"missing source/config for {part}")

        staged_part = tmp_path / part
        shutil.copytree(src_orig, staged_part, symlinks=True)
        count = apply_fs_config(part, staged_part, config)

        if image.exists():
            image.unlink()

        build_ext4_image(part, staged_part, image, config, MERGED_CONTEXTS)

        if not image.is_file() or image.stat().st_size == 0:
            raise SystemExit(f"ext4 builder did not produce {image}")

        fs_magic = Path(image).read_bytes()
        if len(fs_magic) < 1082 or fs_magic[1080:1082] != b"\x53\xef":
            raise SystemExit(f"{part}: generated image is not valid ext4")

        sizes[part] = image.stat().st_size
        print(
            f"[images] [{idx}/{len(selected)}] {part}: {sizes[part]:,} bytes (ext4), "
            f"{count} fs_config entries, {time.time() - t0:.0f}s",
            flush=True,
        )

allocated = {p: math.ceil(s / ALIGNMENT) * ALIGNMENT for p, s in sizes.items()}
total = sum(allocated.values())
print(f"aligned total {total:,} / A04 super group limit {GROUP_LIMIT:,}", flush=True)
if total > GROUP_LIMIT:
    raise SystemExit(f"images exceed A04 super group by {total - GROUP_LIMIT:,} bytes")
