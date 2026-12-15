#!/usr/bin/env bash
# Prepare and start the XYPlan 1.13 research lab in DOSBox.
#
#   bash specs/xyplan-dos/lab/setup.sh
#
# XYPlan binaries are NOT in the repository (third-party): they are copied from
# the local archive. Idempotent: safe to run again.
set -euo pipefail

LAB=/tmp/opencode/xyplan_lab
SRC=${XYPLAN_SRC:-/home/max/DOS_F/MAP.MK}
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

mkdir -p "$LAB/shots" "$LAB/maps" "$LAB/tpl"
for f in XYPLAN.EXE 8PRO.FON XYTITLE.BMP; do
  if [ ! -f "$LAB/$f" ]; then
    [ -f "$SRC/$f" ] || { echo "missing $f in $SRC (set XYPLAN_SRC=...)"; exit 1; }
    cp "$SRC/$f" "$LAB/$f"
  fi
done
cp "$HERE/dosbox.conf" "$LAB/dosbox.conf"
for f in cap.py xyp6.py e1.py probe_taborder.py probe_fields.py; do
  cp "$HERE/$f" "$LAB/$f"
done

# XYPLAN.CFG holds the program's own persisted state (14 B). If it is missing
# XYPlan recreates it on exit, so we only report what is there now.
if [ -f "$LAB/XYPLAN.CFG" ]; then
  echo "XYPLAN.CFG: $(xxd -p "$LAB/XYPLAN.CFG" | tr -d '\n')"
else
  echo "XYPLAN.CFG: absent (XYPlan создаст сам)"
fi

if pgrep -f dosbox >/dev/null; then
  echo "DOSBox already running"
else
  ( cd "$LAB" && setsid dosbox -conf dosbox.conf >dosbox.out 2>&1 & )
  sleep 8
fi
xdotool search --name DOSBox | head -1 > "$LAB/winid"
echo "lab=$LAB win=$(cat "$LAB/winid")"
python3 -c "
import sys; sys.path.insert(0,'$LAB')
import xyp6 as X
print('state:', X.state())
"
