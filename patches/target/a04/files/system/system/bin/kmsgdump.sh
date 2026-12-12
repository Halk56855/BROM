#!/system/bin/sh
# BROM ext4 helper: dumps kernel ring buffer (dmesg) to target path.

out="${1:-/data/local/tmp/kmsg.txt}"
dir="$(dirname "$out")"

[ -n "$dir" ] && mkdir -p "$dir" 2>/dev/null
dmesg > "$out" 2>/dev/null
[ -f "$out" ] && chmod 644 "$out" 2>/dev/null
