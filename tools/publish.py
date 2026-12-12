#!/usr/bin/env python3
"""BROM OTA manifest generator.

Reads ota/links.json (per-device download links), resolves file size and
SHA-256 (from Pixeldrain API or local build artifacts), and writes
ota/latest.json for the OTA repository.

Usage:
    python3 tools/publish.py --version 1.5
    python3 tools/publish.py --version 1.5 --name "BROM 1.5" --date 2026-12-12

links.json:
    {
      "a04":  "https://pixeldrain.com/u/AbCdEf12",
      "a04e": "https://pixeldrain.com/u/GhIjKl34"
    }
"""

import argparse
import hashlib
import json
import os
import pathlib
import re
import sys
import time
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OTA = ROOT / "ota"
LINKS = OTA / "links.json"
DEFAULT_OTA_REPO = os.environ.get("BROM_OTA_REPO", "Halk56855/brom-ota")
DEFAULT_OTA_BRANCH = os.environ.get("BROM_OTA_BRANCH", "main")


def raw_base_url(repo: str, branch: str = DEFAULT_OTA_BRANCH) -> str:
    return f"https://raw.githubusercontent.com/{repo}/refs/heads/{branch}"


def find_local_zip(version: str, dev: str) -> pathlib.Path | None:
    candidates = [
        ROOT / "out" / "target" / dev / f"BROM_v{version}_{dev}.zip",
        ROOT / "out" / dev / f"BROM_v{version}_{dev}.zip",
        ROOT / "out" / f"BROM_v{version}_{dev}.zip",
        ROOT / "dist" / f"BROM_v{version}_{dev}.zip",
    ]
    for p in candidates:
        if p.is_file():
            return p

    for search_dir in (ROOT / "out", ROOT / "dist"):
        if not search_dir.is_dir():
            continue
        for p in sorted(search_dir.rglob("BROM_v*.zip")):
            if dev in p.stem.lower():
                return p
    return None


def local_meta(version: str, dev: str) -> dict:
    """Compute size + sha256 straight from the built zip."""
    p = find_local_zip(version, dev)
    if p is None:
        raise SystemExit(f"missing built zip for device '{dev}' (version {version})")
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return {"size": p.stat().st_size, "sha256": h.hexdigest(), "name": p.name}


def file_id(link: str) -> str:
    cleaned = link.strip().rstrip("/")
    for pattern in (r"/u/([A-Za-z0-9_-]+)$", r"/api/file/([A-Za-z0-9_-]+)"):
        m = re.search(pattern, cleaned)
        if m:
            return m.group(1)
    raise SystemExit(f"not a pixeldrain link: {link}")


def info(fid: str) -> dict:
    url = f"https://pixeldrain.com/api/file/{fid}/info"
    with urllib.request.urlopen(url, timeout=30) as r:
        return json.load(r)


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--version", required=True, help="release version, e.g. 1.5")
    ap.add_argument("--name", default=None, help="display name, default 'BROM <version>'")
    ap.add_argument("--date", default=None, help="build date, default today")
    ap.add_argument("--repo", default=DEFAULT_OTA_REPO, help="OTA repository, e.g. Halk56855/brom-ota")
    ap.add_argument("--branch", default=DEFAULT_OTA_BRANCH, help="OTA branch, default main")
    args = ap.parse_args()

    if not LINKS.is_file():
        sys.exit(f"missing {LINKS} (create ota/links.json first)")

    links = json.loads(LINKS.read_text(encoding="utf-8"))
    raw_url = raw_base_url(args.repo, args.branch)

    devices: dict[str, dict] = {}
    for dev in ("a04", "a04e"):
        link = links.get(dev)
        if not link:
            print(f"warning: no link for {dev}", file=sys.stderr)
            continue

        if "pixeldrain.com" in link:
            fid = file_id(link)
            meta = info(fid)
            url = f"https://pixeldrain.com/api/file/{fid}?download"
            name = meta.get("name") or f"BROM_v{args.version}_{dev}.zip"
            size = meta.get("size")
            sha256 = meta.get("sha256") or meta.get("hash_sha256", "")
            if not size or not sha256:
                local_fallback = find_local_zip(args.version, dev)
                if local_fallback is not None:
                    fallback_meta = local_meta(args.version, dev)
                    size = size or fallback_meta["size"]
                    sha256 = sha256 or fallback_meta["sha256"]
        else:
            meta = local_meta(args.version, dev)
            url = link
            name = meta["name"]
            size = meta["size"]
            sha256 = meta["sha256"]

        notes_md = OTA / "notes" / dev / f"{args.version}.md"
        if not notes_md.is_file():
            notes_md = OTA / "notes" / f"{args.version}.md"

        notes_url = ""
        if notes_md.is_file():
            rel = notes_md.relative_to(OTA).as_posix()
            notes_url = f"{raw_url}/{rel}"
        else:
            print(f"warning: no changelog for {dev}", file=sys.stderr)

        devices[dev] = {
            "version": args.version,
            "version_name": args.name or f"BROM {args.version}",
            "build": args.date or time.strftime("%Y-%m-%d"),
            "url": url,
            "name": name,
            "size": size,
            "sha256": sha256,
            "notes_url": notes_url,
        }

    if not devices:
        sys.exit("no devices with links")

    manifest = {
        "generated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "devices": devices,
    }
    OTA.mkdir(parents=True, exist_ok=True)
    target = OTA / "latest.json"
    target.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    print(f"wrote {target}")
    for dev, d in devices.items():
        print(
            f"  {dev} v{d['version']}  {(d['size'] or 0) / 1e9:.2f} GB  "
            f"sha256 {(d['sha256'] or '')[:16]}…"
        )
    print()
    print("Publish:")
    print("  1) copy ota/latest.json to the OTA repo root and push:")
    print("       cp ota/latest.json ~/brom-ota/")
    print("       cp -r ota/notes ~/brom-ota/")
    print(f"       cd ~/brom-ota && git add . && git commit -m 'BROM {args.version}' && git push")
    print(f"  2) app reads {raw_url}/latest.json")


if __name__ == "__main__":
    main()
