#!/usr/bin/env bash
#
# run_romq_native.sh - run the native (Linux x86_64) RomQ_bot player.
#
# This is the native counterpart of bots/tournament/run_romulus.sh.  RomQ_bot
# (hybrid Romulus fork, v1 patches I-01..I-03)
# reads every playerN.rst in its working directory and writes playerN.trn
# plus the ship state file shipN.rom (shipa.rom/shipb.rom for players 10/11).
# Everything happens in a throw-away sandbox; games/, clients/ and the DOS
# installation are never written to.
#
# Usage:
#   bots/tournament/romq-native/run_romq_native.sh [-g GAME_DIR]
#       [-p PLAYER|all] [-s SANDBOX] [-k] [-c] [-h]
#
# Options:
#   -g DIR   game directory containing playerN.rst and xyplan.dat
#            (default: <repo>/games/G1)
#   -p N     run only player N (1..11); "all" processes every playerN.rst
#            (default: all)
#   -s DIR   sandbox directory.  Recreated on every run unless -k is given.
#            (default: /tmp/opencode/tournament-romulus-native)
#   -k       keep an existing sandbox; shipN.rom state survives between turns
#   -c       after running Romulus, copy the game and validate the TRNs with PHost
#   -h       show this help
#
# Examples:
#   # smoke test: let RomQ_bot play every slot of G1 and check with PHost
#   bots/tournament/romq-native/run_romq_native.sh -c
#
#   # tournament turn: RomQ_bot plays slot 4, keeping its ship state
#   bots/tournament/romq-native/run_romq_native.sh -g games/G1 -p 4 \
#       -s /tmp/opencode/rom4 -k

set -euo pipefail

SCRIPT_DIR=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
ROOT=$(cd -- "$SCRIPT_DIR/../../.." && pwd)

GAME_DIR="$ROOT/games/G1"
PLAYER=all
SANDBOX="${TMPDIR:-/tmp}/opencode/tournament-romq-native"
KEEP=0
CHECK=0
TIMEOUT=${ROMULUS_TIMEOUT:-300}

log()  { printf '[romq-native] %s\n' "$*" >&2; }
die()  { printf '[romq-native] ERROR: %s\n' "$*" >&2; exit 1; }

usage() { sed -n '2,/^$/p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; }

while getopts ":g:p:s:kch" opt; do
  case "$opt" in
    g) GAME_DIR=$OPTARG ;;
    p) PLAYER=$OPTARG ;;
    s) SANDBOX=$OPTARG ;;
    k) KEEP=1 ;;
    c) CHECK=1 ;;
    h) usage; exit 0 ;;
    :) die "option -$OPTARG requires an argument" ;;
    *) die "unknown option -$OPTARG (try -h)" ;;
  esac
done

[ -d "$GAME_DIR" ] || die "game directory not found: $GAME_DIR"
[ "$PLAYER" = all ] || [[ "$PLAYER" =~ ^([1-9]|1[01])$ ]] || die "player must be 1..11 or 'all'"

BIN="$SCRIPT_DIR/build/romq_bot"
if [ ! -x "$BIN" ]; then
  log "binary not built yet; running build.sh"
  "$SCRIPT_DIR/build.sh"
fi
[ -x "$BIN" ] || die "missing native binary: $BIN"

SPECS_DIR="$ROOT/assets/specs"

# ---------------------------------------------------------------------------
# Prepare the sandbox
# ---------------------------------------------------------------------------
if [ "$KEEP" = 1 ] && [ -d "$SANDBOX" ]; then
  log "reusing sandbox $SANDBOX"
else
  log "creating sandbox $SANDBOX"
  rm -rf -- "$SANDBOX"
  mkdir -p -- "$SANDBOX"
fi

# Case-insensitive lookup of a single file in a directory.  The VGA Planets
# data files are shipped as BEAMSPEC.DAT etc. while Romulus opens them in
# lowercase, and Linux is case-sensitive.
find_ci() {
  local dir=$1 name=$2
  [ -d "$dir" ] || return 1
  find "$dir" -maxdepth 1 -type f -iname "$name" -print 2>/dev/null | head -1
}

# Data files: the game directory wins, assets/specs is the fallback.
stage_data() {
  local name=$1 src
  src=$(find_ci "$GAME_DIR" "$name") || true
  if [ -z "$src" ]; then
    src=$(find_ci "$SPECS_DIR" "$name") || true
  fi
  [ -n "$src" ] || return 1
  cp -f -- "$src" "$SANDBOX/$name"
}
for dat in beamspec.dat engspec.dat torpspec.dat hullspec.dat truehull.dat xyplan.dat; do
  stage_data "$dat" || die "missing $dat in $GAME_DIR or $SPECS_DIR"
done
FIZZ_BIN=$(find_ci "$ROOT/clients/PL1_G1" fizz.bin) || true
[ -n "$FIZZ_BIN" ] || FIZZ_BIN=$(find_ci "$GAME_DIR" fizz.bin) || true
[ -n "$FIZZ_BIN" ] && [ -f "$FIZZ_BIN" ] || die "missing fizz.bin (looked in clients/PL1_G1 and $GAME_DIR)"
cp -f -- "$FIZZ_BIN" "$SANDBOX/fizz.bin"

if [ "$PLAYER" = all ]; then
  mapfile -t rsts < <(find "$GAME_DIR" -maxdepth 1 -type f -iname 'player*.rst' 2>/dev/null | sort)
else
  rsts=()
  one=$(find_ci "$GAME_DIR" "player${PLAYER}.rst") || true
  [ -n "$one" ] && rsts=("$one")
fi
[ ${#rsts[@]} -gt 0 ] || die "no RST files found in $GAME_DIR for player '$PLAYER'"
for rst in "${rsts[@]}"; do
  base=$(basename -- "$rst" | tr 'A-Z' 'a-z')
  log "staging $base"
  cp -f -- "$rst" "$SANDBOX/$base"
done

# Drop stale turns/logs but keep ship*.rom when -k is used.
rm -f -- "$SANDBOX"/player*.trn "$SANDBOX"/msgout.log "$SANDBOX"/romulus*.log
if [ "$KEEP" != 1 ]; then
  rm -f -- "$SANDBOX"/ship*.rom
fi

# ---------------------------------------------------------------------------
# Run the native binary
# ---------------------------------------------------------------------------
log "running native Romulus"
rc=0
( cd "$SANDBOX" && timeout "$TIMEOUT" "$BIN" > romulus.log 2>&1 ) || rc=$?
if [ "$rc" = 124 ]; then
  die "Romulus timed out after ${TIMEOUT}s"
fi
[ "$rc" = 0 ] || { log "Romulus exited with rc=$rc; last lines of romulus.log:"; tail -n 20 "$SANDBOX/romulus.log" >&2; exit 1; }

trns=("$SANDBOX"/player*.trn)
if [ ! -e "${trns[0]:-}" ]; then
  log "Romulus produced no TRN files; last lines of romulus.log:"
  tail -n 20 "$SANDBOX/romulus.log" >&2 || true
  exit 1
fi

log "generated ${#trns[@]} TRN file(s):"
for t in "${trns[@]}"; do
  printf '  %-16s %6s bytes\n' "$(basename "$t")" "$(stat -c %s "$t")" >&2
done

# ---------------------------------------------------------------------------
# Optional PHost validation
# ---------------------------------------------------------------------------
turn_of() {
  local f="$1/nextturn.hst"
  [ -f "$f" ] || { echo 0; return; }
  od -An -tu2 -j 18 -N 2 "$f" | tr -d ' \n'
}

if [ "$CHECK" = 1 ]; then
  check_dir="$SANDBOX/phost-check"
  log "validating TRNs with PHost in $check_dir"
  rm -rf -- "$check_dir"
  cp -a -- "$GAME_DIR" "$check_dir"
  for t in "${trns[@]}"; do
    cp -f -- "$t" "$check_dir/"
  done

  phost_bin="$check_dir/phost"
  if [ ! -x "$phost_bin" ]; then
    phost_bin="$ROOT/assets/phost/phost"
    [ -x "$phost_bin" ] || die "no PHost executable found (game dir or assets/phost)"
    cp -f -- "$phost_bin" "$check_dir/phost"
    phost_bin="$check_dir/phost"
  fi

  before=$(turn_of "$check_dir")
  phost_rc=0
  ( cd "$check_dir" && timeout 180 "$phost_bin" -k -Q . . >/dev/null 2>&1 ) || phost_rc=$?
  [ "$phost_rc" = 0 ] || die "PHost failed (rc=$phost_rc); see $check_dir/host.log"
  after=$(turn_of "$check_dir")
  [ "$after" -gt "$before" ] || die "PHost did not advance the turn ($before -> $after); see $check_dir/host.log"
  log "PHost accepted the TRNs: turn $before -> $after"
fi

log "done"
