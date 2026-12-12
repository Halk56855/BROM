#!/usr/bin/env python3
"""Re-sign platform APKs in a staged target tree with the BROM platform key.

Requires the framework signature bypass (services.jar "Allow custom platform
signature") or the ROM will not boot (shared UID mismatch).

Usage: python3 tools/resign.py <target-tree> [--dry-run]
"""
from pathlib import Path
import argparse
import os
import subprocess
import sys

KS = os.environ.get(
    "BROM_KEYSTORE",
    str(Path(__file__).resolve().parents[1] / "keys" / "portsettings.keystore"),
)
ALIAS = os.environ.get("BROM_KEYSTORE_ALIAS", "ps")
PASS = os.environ.get("BROM_KEYSTORE_PASS", "android")

# Samsung platform certificate (CN=Samsung Cert). Only apps signed with this
# may be re-signed; Google/vendor-signed apps must keep their original cert or
# Google Play services rejects them (GoogleCertificatesRslt / GSF auth).
SAMSUNG_PLATFORM = "34df0e7a9f1cf1892e45c056b4973cd81ccf148a4050d11aea4ac5a65f900a42"
BROM = "4bfab5b84a01cf0f84cb72ba51f0c5d7e9755559af5c90c7059082621f35b4ce"


def signer_digest(apk: Path) -> str | None:
    out = subprocess.run(
        ["apksigner", "verify", "--print-certs", str(apk)],
        capture_output=True,
        text=True,
    ).stdout
    for line in out.splitlines():
        if "Signer #1 certificate SHA-256 digest:" in line:
            return line.split(":", 1)[1].strip().lower()
    return None


def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("target_tree", help="staged target tree directory")
    ap.add_argument("--dry-run", action="store_true", help="check without modifying APKs")
    args = ap.parse_args()

    root = Path(args.target_tree).resolve()
    if not root.is_dir():
        sys.exit(f"[resign] ERROR: target tree not found: {root}")

    # Re-signing changes SELinux seinfo, so the custom cert MUST be mapped to
    # platform in plat_mac_permissions.xml or system providers get app_data_file
    # (with MLS categories) and system_server cannot create their data dirs.
    mac = root / "system/system/etc/selinux/plat_mac_permissions.xml"
    der = subprocess.check_output(
        ["keytool", "-exportcert", "-keystore", KS, "-alias", ALIAS, "-storepass", PASS],
        stderr=subprocess.DEVNULL,
    )
    cert = der.hex()
    if not mac.is_file() or cert not in mac.read_text(errors="replace"):
        sys.exit(
            "[resign] ERROR: platform cert is not mapped in "
            f"{mac}; boot would fail (add it to plat_mac_permissions.xml first)"
        )
    print("[resign] platform seinfo mapping OK", flush=True)

    # Remove stale .idsig files to avoid v4 signature mismatches on ext4 images
    for old in root.rglob("*.idsig"):
        if not args.dry_run:
            old.unlink()

    apks = sorted(p for p in root.rglob("*.apk") if p.is_file())
    print(f"[resign] {len(apks)} apks", flush=True)

    ok = fail = skip = 0
    for i, apk in enumerate(apks, 1):
        if i % 50 == 0:
            print(f"[resign] [{i}/{len(apks)}]", flush=True)
        if args.dry_run:
            continue

        cur = signer_digest(apk)
        if cur not in (SAMSUNG_PLATFORM, BROM):
            skip += 1
            continue

        aligned = apk.with_suffix(".aligned.apk")
        try:
            subprocess.run(
                ["zipalign", "-p", "-f", "4", str(apk), str(aligned)],
                check=True,
                capture_output=True,
            )
            aligned.replace(apk)
            subprocess.run(
                [
                    "apksigner",
                    "sign",
                    "--ks", KS,
                    "--ks-key-alias", ALIAS,
                    "--ks-pass", f"pass:{PASS}",
                    "--key-pass", f"pass:{PASS}",
                    "--v4-signing-enabled", "false",
                    str(apk),
                ],
                check=True,
                capture_output=True,
            )
            ok += 1
        except subprocess.CalledProcessError as e:
            fail += 1
            print(f"[resign] FAIL {apk.relative_to(root)}: {e}", flush=True)

    print(f"[resign] signed={ok} failed={fail} skipped_non_platform={skip}")


if __name__ == "__main__":
    main()
