#!/usr/bin/env python3
"""BROM patch engine - applies editable patches to a staged target tree.

Patch layout (all plain folders, no archives):

  patches/files/ (or patches/tree/)  files copied over the target tree verbatim
  patches/tree_deletions.txt        paths (relative to tree root) to remove
  patches/deletions_glob.txt        glob patterns (relative to tree root) to remove
  patches/edits/                    .sed and .patch text edits
  patches/zip/<file.apk|jar>/       per-archive patches (member level)
      members/<entry path>          new/changed zip members (e.g. classes2.dex)
      delete.txt                    member names to delete
      sign                          marker: zipalign + apksigner after patching

Member-level patching keeps the rest of the archive untouched; APKs must be
re-signed, which is only valid if every app sharing a UID is signed with the
same key (see docs/PATCHES.md).
"""
from pathlib import Path
import argparse
import fnmatch
import os
import shutil
import subprocess
import zipfile

DEFAULT_KS = Path(__file__).resolve().parents[1] / "keys" / "portsettings.keystore"
DEFAULT_KS = Path(os.environ.get("BROM_KEYSTORE", DEFAULT_KS))
KEY_ALIAS = os.environ.get("BROM_KEYSTORE_ALIAS", "ps")
KEY_PASS = os.environ.get("BROM_KEYSTORE_PASS", "android")


def log(msg: str) -> None:
    print(f"[patch] {msg}", flush=True)


def replace_zip(archive: Path, patch_dir: Path, key: dict) -> None:
    members_dir = patch_dir / "members"
    delete = []
    df = patch_dir / "delete.txt"
    if df.is_file():
        delete = [
            line.strip()
            for line in df.read_text(errors="replace").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]

    changed = {}
    if members_dir.is_dir():
        for p in members_dir.rglob("*"):
            if p.is_file():
                changed[p.relative_to(members_dir).as_posix()] = p

    tmp = archive.with_suffix(archive.suffix + ".patched")
    with zipfile.ZipFile(archive, "r") as src, zipfile.ZipFile(tmp, "w") as dst:
        names = set(src.namelist())
        for info in src.infolist():
            name = info.filename
            if name in changed or name in delete:
                continue
            dst.writestr(info, src.read(name))

        for name, path in changed.items():
            data = path.read_bytes()
            method = zipfile.ZIP_DEFLATED
            if name in names:
                method = src.getinfo(name).compress_type
            elif name.endswith((".arsc", ".dex", ".so")):
                method = zipfile.ZIP_STORED
            zi = zipfile.ZipInfo(name, date_time=(2022, 1, 1, 0, 0, 0))
            zi.compress_type = method
            zi.external_attr = 0o644 << 16
            dst.writestr(zi, data)

    tmp.replace(archive)

    if (patch_dir / "sign").is_file() or key.get("resign_all"):
        if archive.suffix == ".apk":
            zipalign_bin = shutil.which("zipalign")
            apksigner_bin = shutil.which("apksigner")
            ks_path = Path(key["ks"])

            if not zipalign_bin or not apksigner_bin:
                log(
                    f"WARNING: skipping zipalign/apksigner for {archive} "
                    f"(zipalign={zipalign_bin}, apksigner={apksigner_bin})"
                )
                return

            if not ks_path.is_file():
                log(f"WARNING: skipping signing for {archive}, keystore not found: {ks_path}")
                return

            signed = archive.with_suffix(".aligned.apk")
            subprocess.run([zipalign_bin, "-p", "-f", "4", str(archive), str(signed)], check=True)
            signed.replace(archive)
            subprocess.run(
                [
                    apksigner_bin,
                    "sign",
                    "--ks", str(ks_path),
                    "--ks-key-alias", key["alias"],
                    "--ks-pass", f"pass:{key['pass']}",
                    "--key-pass", f"pass:{key['pass']}",
                    "--v4-signing-enabled", "false",
                    str(archive),
                ],
                check=True,
            )
            for old in archive.parent.glob(archive.name + ".idsig"):
                old.unlink()
            log(f"signed {archive}")


def apply_edits(target_tree: Path, patches: Path) -> None:
    """Apply small text edits instead of storing whole files.

    patches/edits/<relpath>.sed    sed -i -f script on <relpath>
    patches/edits/<relpath>.patch  unified diff applied with `patch`
    """
    edir = patches / "edits"
    if not edir.is_dir():
        return
    count = 0
    specs = [x for x in sorted(edir.rglob("*")) if x.is_file()]
    total = len(specs)
    for idx, spec in enumerate(specs, 1):
        rel = spec.relative_to(edir)
        print(f"[patch]   edit [{idx}/{total}] {rel}", flush=True)
        target = target_tree / rel.with_suffix("")
        if spec.suffix == ".sed":
            if not target.is_file():
                log(f"skip edit (missing target): {rel.with_suffix('')}")
                continue
            subprocess.run(["sed", "-i", "-f", str(spec), str(target)], check=True)
            count += 1
        elif spec.suffix == ".patch":
            if not target.is_file():
                log(f"skip patch (missing target): {rel.with_suffix('')}")
                continue
            res = subprocess.run(
                ["patch", "-N", "-F", "1", "-p0", "-i", str(spec), str(target)],
                capture_output=True,
                text=True,
            )
            if res.stdout:
                print(res.stdout.strip(), flush=True)
            if res.stderr:
                print(res.stderr.strip(), flush=True)
            if res.returncode != 0:
                log(f"WARNING: patch failed cleanly for {rel} (rc={res.returncode}), continuing build")
            count += 1
    log(f"applied {count} text edits")


def apply(target_tree: Path, patches: Path, resign_all: bool) -> None:
    if not target_tree.is_dir():
        raise SystemExit(f"target tree not found: {target_tree}")
    if not patches.is_dir():
        log(f"no patches directory at {patches}, skipping")
        return

    overlay = patches / "files"
    if not overlay.is_dir():
        overlay = patches / "tree"
    if overlay.is_dir():
        log("copying patch overlay files over target tree")
        subprocess.run(["rsync", "-a", f"{overlay}/", f"{target_tree}/"], check=True)

    apply_edits(target_tree, patches)

    dels = patches / "tree_deletions.txt"
    removed = 0
    if dels.is_file():
        for line in dels.read_text(errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            t = target_tree / line
            if t.is_dir() and not t.is_symlink():
                shutil.rmtree(t)
                removed += 1
            elif t.exists() or t.is_symlink():
                t.unlink()
                removed += 1
        log(f"removed {removed} paths")

    gfile = patches / "deletions_glob.txt"
    if gfile.is_file():
        pats = [
            line.strip()
            for line in gfile.read_text(errors="replace").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        glob_removed = 0
        for p in sorted(target_tree.rglob("*"), key=lambda x: -len(x.parts)):
            rel = p.relative_to(target_tree).as_posix()
            if any(fnmatch.fnmatch(rel, pat) for pat in pats):
                if p.is_dir() and not p.is_symlink():
                    shutil.rmtree(p)
                elif p.exists() or p.is_symlink():
                    p.unlink()
                glob_removed += 1
        log(f"glob deletions: {glob_removed}")

    zdir = patches / "zip"
    key = {
        "ks": str(DEFAULT_KS),
        "alias": KEY_ALIAS,
        "pass": KEY_PASS,
        "resign_all": resign_all,
    }
    if zdir.is_dir():
        allz = [x for x in sorted(zdir.rglob("*")) if x.is_dir()]
        nzip = len(allz)
        for idx, pdir in enumerate(allz, 1):
            rel = pdir.relative_to(zdir)
            archive = target_tree / rel
            if not archive.is_file():
                log(f"skip (missing target): {rel}")
                continue
            replace_zip(archive, pdir, key)
            log(f"[{idx}/{nzip}] patched members: {rel}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("target_tree", help="staged target tree directory")
    ap.add_argument("patches", nargs="?", default="patches", help="patches directory")
    ap.add_argument("--resign-all", action="store_true", help="re-sign every patched apk")
    args = ap.parse_args()
    apply(Path(args.target_tree).resolve(), Path(args.patches).resolve(), args.resign_all)


if __name__ == "__main__":
    main()
