#!/usr/bin/env python3
"""Upload the built BROM ZIPs and publish the OTA manifest.

Two backends:

    python3 tools/upload.py --version 1.6                  # pixeldrain (interactive key)
    python3 tools/upload.py --version 1.6 --r2             # Cloudflare R2 (needs ota/r2.json)
    python3 tools/upload.py --version 1.6 --r2 --publish   # + ota/latest.json

Pixeldrain asks for the API key (hidden) and verifies SHA-256 through the API.
R2 reads the endpoint/bucket/public URL from ota/r2.json, asks for the access
key pair (or takes R2_ACCESS_KEY_ID / R2_SECRET_ACCESS_KEY), uploads with
curl's SigV4 signer and verifies size + ETag (MD5) on the public URL.
"""

import argparse
import base64
import getpass
import hashlib
import http.client
import json
import os
import pathlib
import ssl
import subprocess
import sys
import time
import urllib.parse
import urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
DIST = ROOT / "dist"
OTA = ROOT / "ota"
KEY_FILE = pathlib.Path.home() / ".config" / "pixeldrain" / "key"
R2_CONF = OTA / "r2.json"
HOST = "pixeldrain.com"
DEFAULT_OTA_REPO = os.environ.get("BROM_OTA_REPO", "Halk56855/brom-ota")
DEFAULT_OTA_BRANCH = os.environ.get("BROM_OTA_BRANCH", "main")


# ---------------------------------------------------------------- shared

def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return "%.1f %s" % (n, unit)
        n /= 1024
    return "%.1f GB" % n


def clock(s: float) -> str:
    s = int(max(0, s))
    if s >= 3600:
        return "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)
    return "%02d:%02d" % (s // 60, s % 60)


def md5_of(path: pathlib.Path) -> str:
    h = hashlib.md5()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_of(path: pathlib.Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(4 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def prompt(label: str) -> str:
    print("%s (input is hidden, press Enter to confirm):" % label)
    value = getpass.getpass("  > ").strip()
    if not value:
        sys.exit("nothing entered")
    return value


def resolve(args) -> dict:
    files = {}
    for dev in (args.device or ["a04", "a04e"]):
        candidates = [
            OUT / "target" / dev / f"BROM_v{args.version}_{dev}.zip",
            OUT / dev / f"BROM_v{args.version}_{dev}.zip",
            OUT / f"BROM_v{args.version}_{dev}.zip",
            DIST / f"BROM_v{args.version}_{dev}.zip",
        ]
        found = next((p for p in candidates if p.is_file()), None)
        if not found:
            for base_dir in (OUT / "target" / dev, OUT, DIST):
                if base_dir.is_dir():
                    matches = sorted(base_dir.rglob(f"BROM_v{args.version}*{dev}*.zip"))
                    if matches:
                        found = matches[-1]
                        break
        if not found:
            for base_dir in (OUT / "target" / dev, OUT, DIST):
                if base_dir.is_dir():
                    matches = sorted(base_dir.rglob("BROM_v*.zip"))
                    if matches:
                        found = matches[-1]
                        break
        if not found:
            sys.exit(f"missing built zip for device '{dev}' (version {args.version})")
        files[dev] = found
    return files


# ---------------------------------------------------------------- pixeldrain

def pd_key() -> str:
    key = os.environ.get("PIXELDRAIN_KEY", "").strip()
    if not key and KEY_FILE.is_file():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    return key or prompt("Pixeldrain API key")


def pd_auth(key: str) -> str:
    return "Basic " + base64.b64encode((":" + key).encode()).decode()


def pd_request(method: str, path: str, key: str = "") -> tuple:
    conn = http.client.HTTPSConnection(HOST, timeout=120, context=ssl.create_default_context())
    try:
        conn.request(method, path, headers={"Authorization": pd_auth(key)} if key else {})
        resp = conn.getresponse()
        return resp.status, resp.read()
    finally:
        conn.close()


def pd_preflight(key: str) -> None:
    print("checking pixeldrain…", end=" ", flush=True)
    try:
        status, body = pd_request("GET", "/api/user", key)
    except Exception as exc:
        sys.exit("\n  cannot reach %s: %s" % (HOST, exc))
    if status == 401:
        sys.exit("\n  key rejected (authentication_failed)")
    if status >= 400:
        sys.exit("\n  HTTP %s: %s" % (status, body[:200].decode(errors="replace")))
    try:
        who = json.loads(body).get("username") or "account"
    except json.JSONDecodeError:
        who = "account"
    print("ok (%s)" % who)


def pd_uploads(key: str, path: pathlib.Path) -> str:
    size = path.stat().st_size
    print("uploading %s (%s)" % (path.name, human(size)))
    conn = http.client.HTTPSConnection(HOST, timeout=120, context=ssl.create_default_context())
    try:
        conn.putrequest("PUT", "/api/file/" + urllib.parse.quote(path.name))
        conn.putheader("Authorization", pd_auth(key))
        conn.putheader("Content-Type", "application/octet-stream")
        conn.putheader("Content-Length", str(size))
        conn.endheaders()
        sent, t0, last = 0, time.time(), 0.0
        with path.open("rb") as f:
            while True:
                chunk = f.read(1 << 20)
                if not chunk:
                    break
                conn.send(chunk)
                sent += len(chunk)
                now = time.time()
                if now - last >= 0.2:
                    last = now
                    rate = sent / max(now - t0, 0.001)
                    sys.stdout.write("\r  %5.1f%%  %8s  %s/s  left %s   " % (
                        sent * 100.0 / size, human(sent), human(rate),
                        clock((size - sent) / max(rate, 1))))
                    sys.stdout.flush()
        sys.stdout.write("\r  100.0%%  %s  done%s\n" % (human(size), " " * 24))
        resp = conn.getresponse()
        body = resp.read()
    finally:
        conn.close()

    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        sys.exit("  unexpected response: %r" % body[:300])
    fid = data.get("id") or (data.get("file") or {}).get("id")
    if not fid:
        sys.exit("  upload rejected: %s" % json.dumps(data)[:400])
    return fid


def pd_verify(fid: str, path: pathlib.Path) -> None:
    status, body = pd_request("GET", "/api/file/%s/info" % fid)
    if status >= 400:
        sys.exit("  verification failed: HTTP %s" % status)
    info = json.loads(body)
    print("  verifying…", end=" ", flush=True)
    if info.get("size") != path.stat().st_size:
        sys.exit("size mismatch: local %s, remote %s" % (path.stat().st_size, info.get("size")))
    local = sha256_of(path)
    remote = info.get("hash_sha256", "")
    if remote and remote != local:
        sys.exit("sha256 mismatch: local %s, remote %s" % (local, remote))
    print("ok (sha256 %s…)" % local[:16])


# ---------------------------------------------------------------- R2

def r2_conf() -> dict:
    if not R2_CONF.is_file():
        sys.exit("missing %s - see docs/R2.md" % R2_CONF)
    conf = json.loads(R2_CONF.read_text(encoding="utf-8"))
    for key in ("endpoint", "bucket", "public"):
        if not conf.get(key):
            sys.exit("%s needs %r (see docs/R2.md)" % (R2_CONF, key))
    return conf


def r2_keys() -> tuple:
    ak = os.environ.get("R2_ACCESS_KEY_ID", "").strip()
    sk = os.environ.get("R2_SECRET_ACCESS_KEY", "").strip()
    if not ak:
        ak = prompt("R2 access key id")
    if not sk:
        sk = prompt("R2 secret access key")
    return ak, sk


def r2_preflight(conf: dict, ak: str, sk: str) -> None:
    url = "%s/%s/" % (conf["endpoint"].rstrip("/"), conf["bucket"])
    print("checking R2 bucket…", end=" ", flush=True)
    out = subprocess.run(
        ["curl", "-sS", "-o", "/dev/null", "-w", "%{http_code}",
         "--aws-sigv4", "aws:amz:auto:s3", "--user", "%s:%s" % (ak, sk),
         "-X", "GET", url + "?list-type=2&max-keys=1"],
        capture_output=True, text=True)
    code = (out.stdout or "").strip()
    if out.returncode != 0:
        sys.exit("\n  curl failed: %s" % out.stderr.strip()[:200])
    if code in ("401", "403"):
        sys.exit("\n  credentials rejected (HTTP %s)" % code)
    if code not in ("200",):
        sys.exit("\n  unexpected HTTP %s for %s" % (code, conf["bucket"]))
    print("ok (%s)" % conf["bucket"])


def r2_upload(conf: dict, ak: str, sk: str, path: pathlib.Path) -> None:
    url = "%s/%s/%s" % (conf["endpoint"].rstrip("/"), conf["bucket"], urllib.parse.quote(path.name))
    size = path.stat().st_size
    print("uploading %s (%s)" % (path.name, human(size)))
    cmd = ["curl", "--fail-with-body", "-T", str(path), "-sS",
           "--aws-sigv4", "aws:amz:auto:s3", "--user", "%s:%s" % (ak, sk),
           "-o", "/dev/null", "-w", "%{http_code} %{speed_upload}",
           url]
    started = time.time()
    out = subprocess.run(cmd, capture_output=True, text=True)
    took = time.time() - started
    if out.returncode != 0:
        sys.exit("  upload failed: %s" % ((out.stdout or out.stderr).strip()[:300]))
    print("  done in %.1f s (%.1f MB/s)" % (took, size / 1e6 / max(took, 0.1)))


def r2_verify(conf: dict, path: pathlib.Path) -> str:
    url = "%s/%s" % (conf["public"].rstrip("/"), urllib.parse.quote(path.name))
    print("  verifying…", end=" ", flush=True)
    req = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            length = int(resp.headers.get("Content-Length") or 0)
            etag = (resp.headers.get("ETag") or "").strip('"')
            status = resp.status
    except Exception as exc:
        sys.exit("  public URL not reachable (%s) - is the bucket public?" % exc)
    if status != 200:
        sys.exit("  public URL returned %s" % status)
    if length != path.stat().st_size:
        sys.exit("size mismatch: local %s, remote %s" % (path.stat().st_size, length))
    local_md5 = md5_of(path)
    if etag and "-" not in etag and etag.lower() != local_md5:
        sys.exit("md5 mismatch: local %s, etag %s" % (local_md5, etag))
    print("ok (%s, etag %s…)" % (human(length), (etag or "-")[:12]))
    return url


# ---------------------------------------------------------------- main

def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", required=True)
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--device", action="append", choices=["a04", "a04e"])
    ap.add_argument("--r2", action="store_true", help="upload to Cloudflare R2")
    ap.add_argument("--force", action="store_true", help="ignore already-uploaded files")
    ap.add_argument("--repo", default=DEFAULT_OTA_REPO, help="OTA repository, e.g. Halk56855/brom-ota")
    ap.add_argument("--branch", default=DEFAULT_OTA_BRANCH, help="OTA branch, default main")
    args = ap.parse_args()

    files = resolve(args)
    total = sum(p.stat().st_size for p in files.values())
    print("BROM %s — %d file(s), %s total" % (args.version, len(files), human(total)))
    for dev, p in files.items():
        print("  %-4s %s" % (dev, p))
    print()

    links = {}
    if (OTA / "links.json").is_file():
        try:
            links = json.loads((OTA / "links.json").read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            links = {}

    if args.r2:
        conf = r2_conf()
        ak, sk = r2_keys()
        r2_preflight(conf, ak, sk)
        print()
        for dev, path in files.items():
            r2_upload(conf, ak, sk, path)
            links[dev] = r2_verify(conf, path)
    else:
        key = pd_key()
        pd_preflight(key)
        print()
        for dev, path in files.items():
            fid = pd_uploads(key, path)
            pd_verify(fid, path)
            links[dev] = "https://pixeldrain.com/u/%s" % fid

    OTA.mkdir(parents=True, exist_ok=True)
    (OTA / "links.json").write_text(json.dumps(links, indent=2) + "\n", encoding="utf-8")

    print()
    print("Links")
    for dev, url in links.items():
        print("  %-4s %s" % (dev, url))
    print("  links.json written")

    if args.publish:
        print()
        subprocess.run(
            [
                sys.executable,
                str(ROOT / "tools" / "publish.py"),
                "--version", args.version,
                "--repo", args.repo,
                "--branch", args.branch,
            ],
            check=True,
        )
        print()
        print(f"Next: commit ota/latest.json + ota/notes to {args.repo}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit("\naborted")
