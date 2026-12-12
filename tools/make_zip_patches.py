#!/usr/bin/env python3
"""Convert whole patched APKs/JARs into member-level patch folders.

For every archive in <patches>/tree that also exists in a baseline tree, this
writes <patches>/zip/<rel>/members/... plus delete.txt (and a `sign` marker
for APKs), then removes the whole archive from <patches>/tree.

Usage:
    python3 tools/make_zip_patches.py --baseline <root> [--patches patches]

<root> must have the same layout as <patches>/tree (system/, vendor/, ...).
"""
from pathlib import Path
import argparse
import shutil
import zipfile

ARCHIVE = (".apk", ".jar")


def crc_map(z: zipfile.ZipFile) -> dict[str, tuple[int, int]]:
    return {info.filename: (info.CRC, info.file_size) for info in z.infolist()}


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--baseline", required=True, help="baseline tree root directory")
    ap.add_argument("--patches", default="patches", help="patches directory")
    args = ap.parse_args()

    patches = Path(args.patches).resolve()
    tree = patches / "tree"
    base_root = Path(args.baseline).resolve()
    zout = patches / "zip"

    if not tree.is_dir():
        raise SystemExit(f"patch tree not found: {tree}")
    if not base_root.is_dir():
        raise SystemExit(f"baseline root not found: {base_root}")

    zout.mkdir(parents=True, exist_ok=True)

    archives = [p for p in sorted(tree.rglob("*")) if p.suffix in ARCHIVE and p.is_file()]
    print(f"[zip-patch] {len(archives)} archives in patch tree", flush=True)

    converted = 0
    for src in archives:
        rel = src.relative_to(tree)
        base = base_root / rel
        if not base.is_file():
            print(f"[zip-patch] new file (kept whole): {rel}", flush=True)
            continue

        try:
            with zipfile.ZipFile(src, "r") as zs, zipfile.ZipFile(base, "r") as zb:
                ms, mb = crc_map(zs), crc_map(zb)
                changed = [n for n, v in ms.items() if mb.get(n) != v]
                deleted = [n for n in mb if n not in ms]

                if not changed and not deleted:
                    print(f"[zip-patch] identical: {rel}", flush=True)
                    continue

                out = zout / rel
                if out.exists():
                    shutil.rmtree(out)
                mem = out / "members"
                mem.mkdir(parents=True)

                for n in changed:
                    dest = mem / n
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    dest.write_bytes(zs.read(n))

                if deleted:
                    (out / "delete.txt").write_text("\n".join(deleted) + "\n")
                if src.suffix == ".apk":
                    (out / "sign").write_text("")
        except zipfile.BadZipFile:
            print(f"[zip-patch] not a zip, kept whole: {rel}", flush=True)
            continue

        src.unlink()
        converted += 1
        print(f"[zip-patch] {rel}: {len(changed)} changed, {len(deleted)} deleted", flush=True)

    print(f"[zip-patch] converted {converted} archives -> {zout}", flush=True)


if __name__ == "__main__":
    main()
