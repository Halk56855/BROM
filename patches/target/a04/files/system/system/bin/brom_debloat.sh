#!/system/bin/sh
# Applies the optional debloat selection written by the BROM AROMA installer.
# The read-only system image is never touched: apps are disabled for user 0.

MAP_FILE="/cache/brom_debloat.map"
PROP_FILE="/cache/brom_debloat.prop"

[ -f "$MAP_FILE" ] || exit 0
[ -f "$PROP_FILE" ] || exit 0

while IFS="$(printf '\t')" read -r key pkg || [ -n "$key" ]; do
  key="${key%$'\r'}"
  pkg="${pkg%$'\r'}"
  [ -n "$key" ] || continue
  [ -n "$pkg" ] || continue
  case "$key" in
    \#*) continue ;;
  esac

  if grep -q -F "${key}=1" "$PROP_FILE" 2>/dev/null; then
    pm disable-user --user 0 "$pkg" >/dev/null 2>&1
  fi
done < "$MAP_FILE"

mv "$PROP_FILE" /cache/brom_debloat.applied 2>/dev/null
mv "$MAP_FILE" /cache/brom_debloat.map.applied 2>/dev/null
