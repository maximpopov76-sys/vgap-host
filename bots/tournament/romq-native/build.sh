#!/usr/bin/env bash
#
# build.sh - compile the native (Free Pascal / Linux x86_64) RomQ_bot.
#
# RomQ_bot is a hybrid fork of Romulus native (separate from
# bots/tournament/romulus-native). The sources were written for Turbo Pascal 7.
# They are compiled in TP mode with byte-packed records so that the on-disk RST
# structures keep their DOS layout (107-byte ship, 85-byte planet, 156-byte
# starbase, ...).
#
# Usage: build.sh
# Environment:
#   FPC        path to the fpc compiler (default: fpc from PATH, then the local
#              install made by setup-fpc.sh)
#   OUTDIR     output directory (default: <this dir>/build)

set -euo pipefail

HERE=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
SRC="$HERE/src"
OUTDIR=${OUTDIR:-$HERE/build}
LOCAL_FPC=${LOCAL_FPC:-$HOME/.local/share/romulus-native/fpc/bin/fpc}

log() { printf '[romq-native] %s\n' "$*" >&2; }
die() { printf '[romq-native] ERROR: %s\n' "$*" >&2; exit 1; }

if [ -n "${FPC:-}" ]; then
  FPC_BIN=$FPC
elif command -v fpc >/dev/null 2>&1; then
  FPC_BIN=$(command -v fpc)
elif [ -x "$LOCAL_FPC" ]; then
  FPC_BIN=$LOCAL_FPC
else
  log "no fpc found; running setup-fpc.sh"
  "$HERE/setup-fpc.sh"
  FPC_BIN=$LOCAL_FPC
fi

[ -d "$SRC" ] || die "source directory missing: $SRC"
mkdir -p "$OUTDIR/units" "$OUTDIR"

log "compiler: $FPC_BIN ($("$FPC_BIN" -iV 2>/dev/null || echo unknown))"
"$FPC_BIN" -Mtp -CPPACKRECORD=1 \
  -Fu"$SRC" \
  -FU"$OUTDIR/units" \
  -FE"$OUTDIR" \
  -o"$OUTDIR/romq_bot" \
  "$SRC/romulus.pas"

[ -x "$OUTDIR/romq_bot" ] || die "build failed: no binary produced"
log "built $OUTDIR/romq_bot"
