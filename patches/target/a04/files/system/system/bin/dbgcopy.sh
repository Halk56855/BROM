#!/system/bin/sh
# BROM ext4 diagnostic dump helper: collects ANR traces, audit log, and dmesg.

OUT_DIR="/data/local/tmp/dbg"
mkdir -p "$OUT_DIR" 2>/dev/null || exit 1

for f in /data/anr/*; do
  [ -e "$f" ] && [ -f "$f" ] && cp -f "$f" "$OUT_DIR/" 2>/dev/null
done

[ -f /data/misc/audit/audit.log ] && cp -f /data/misc/audit/audit.log "$OUT_DIR/" 2>/dev/null
dmesg > "$OUT_DIR/kmsg.txt" 2>/dev/null

chmod -R 644 "$OUT_DIR" 2>/dev/null
chmod 755 "$OUT_DIR" 2>/dev/null
