#!/system/bin/sh
# BROM: remove only the OTA package that this device downloaded and flashed.
# Every path is validated: Download/ directory, BROM package name, this device.

P="/storage/emulated/0/.brom_ota_pending"
[ -f "$P" ] || exit 0

DEVICE="$(getprop ro.brom.device)"
[ -n "$DEVICE" ] || DEVICE="$(getprop ro.product.device)"
[ -n "$DEVICE" ] || exit 0

while IFS= read -r f || [ -n "$f" ]; do
  f="${f%$'\r'}"
  [ -n "$f" ] || continue

  case "$f" in
    /sdcard/*) f="/storage/emulated/0/${f#/sdcard/}" ;;
  esac

  case "$f" in
    /storage/emulated/0/Download/BROM_v*_"$DEVICE".zip) ;;
    *) continue ;;
  esac

  case "$(basename "$f")" in
    BROM_v*_"$DEVICE".zip) ;;
    *) continue ;;
  esac

  [ -f "$f" ] && rm -f "$f" 2>/dev/null
done < "$P"

rm -f "$P" 2>/dev/null
