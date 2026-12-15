#!/usr/bin/env bash
# Run The Q (DOS host-side AI) against a VGA Planets game directory.
#
# The Q is an AUXHOST program: it edits the host data files (*.HST) in place
# and keeps its memory in PLAYERn.QM.  It does NOT write a TRN file.
#
# GAME_DIR must be a writable COPY of a game (The Q overwrites HST files).
# The script refuses directories under games/, clients/ or DOS_F.
set -euo pipefail

SELF=$(readlink -f "$0")
SCRIPT_DIR=$(cd "$(dirname "$0")" && pwd)
PROJECT_DIR=$(cd "$SCRIPT_DIR/../.." && pwd)
DOSBOX_CONF=${DOSBOX_CONF:-$SCRIPT_DIR/dosbox-q.conf}
Q_SRC=${Q_SRC:-/home/max/DOS_F/BOTS/Q/Q}
DOSBOX=${DOSBOX:-dosbox}
PHOST=${PHOST:-$PROJECT_DIR/assets/phost/phost}
RACE=2
TIMEOUT=${Q_TIMEOUT:-300}
FORCE=0
MODE=run
GAME_DIR=

die() { echo "error: $*" >&2; exit 1; }
warn() { echo "warning: $*" >&2; }

usage() {
    cat <<'EOF'
Usage:
  run_q.sh [-r RACE] GAME_DIR            run Q once in DOSBox
  run_q.sh --install-auxhost [-r RACE] GAME_DIR
                                        install Q + AUXHOST1.INI only
  run_q.sh --phost [-r RACE] GAME_DIR    install AUXHOST1.INI and run one
                                        PHost turn (Q is executed by PHost)
  run_q.sh --auxhost-run -r RACE         internal: called by PHost from
                                        AUXHOST1.INI (uses the current dir)

Options:
  -r, --race N       race number for The Q to play (default: 2)
      --q-src DIR    The Q distribution (default: /home/max/DOS_F/BOTS/Q/Q)
      --phost-bin B  PHost executable (default: assets/phost/phost)
      --dosbox BIN   DOSBox executable (default: dosbox)
      --timeout SEC  DOSBox timeout (default: 300)
  -f, --force        run even if a TRN for the race already exists
  -h, --help

Examples:
  cp -a games/G1 /tmp/opencode/g1 && chmod -R u+w /tmp/opencode/g1
  bots/tournament/run_q.sh -r 2 /tmp/opencode/g1
  bots/tournament/run_q.sh --phost -r 2 /tmp/opencode/g1
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        -r|--race)        RACE=${2:?missing race}; shift 2 ;;
        --q-src)          Q_SRC=${2:?missing dir}; shift 2 ;;
        --phost-bin)      PHOST=${2:?missing binary}; shift 2 ;;
        --dosbox)         DOSBOX=${2:?missing binary}; shift 2 ;;
        --timeout)        TIMEOUT=${2:?missing seconds}; shift 2 ;;
        --install-auxhost) MODE=auxhost; shift ;;
        --phost)          MODE=phost; shift ;;
        --auxhost-run)    MODE=auxhost-run; GAME_DIR=$PWD; shift ;;
        -f|--force)       FORCE=1; shift ;;
        -h|--help)        usage; exit 0 ;;
        -*)               die "unknown option: $1 (try --help)" ;;
        *)                GAME_DIR=$1; shift ;;
    esac
done

[ -n "$GAME_DIR" ] || die "GAME_DIR is required (try --help)"
[ -d "$GAME_DIR" ] || die "not a directory: $GAME_DIR"
GAME_DIR=$(cd "$GAME_DIR" && pwd)

case "$GAME_DIR" in
    "$PROJECT_DIR"/games|"$PROJECT_DIR"/games/*|\
    "$PROJECT_DIR"/clients|"$PROJECT_DIR"/clients/*|\
    /home/max/DOS_F|/home/max/DOS_F/*)
        die "refusing to write to read-only source directory: $GAME_DIR" ;;
esac

[ -f "$DOSBOX_CONF" ] || die "DOSBox config not found: $DOSBOX_CONF"
[ -d "$Q_SRC" ] || die "The Q distribution not found: $Q_SRC"
command -v "$DOSBOX" >/dev/null 2>&1 || die "DOSBox not found: $DOSBOX"

find_one() { find "$GAME_DIR" -maxdepth 1 -iname "$1" -print -quit; }

install_q() {
    local f
    for f in Q.EXE QPLAYER.Q QNAMES.TXT Q.REG; do
        [ -f "$Q_SRC/$f" ] || continue
        cp -f "$Q_SRC/$f" "$GAME_DIR/$f"
    done
    [ -f "$GAME_DIR/Q.EXE" ] || die "Q.EXE missing after install"
    [ -f "$GAME_DIR/QPLAYER.Q" ] || die "QPLAYER.Q missing after install"
}

check_race() {
    [ -n "$(find_one "player${RACE}.rst")" ] \
        || warn "player${RACE}.rst not found - is race $RACE part of this game?"
    if [ "$FORCE" -eq 0 ] && [ -n "$(find_one "player${RACE}.trn")" ]; then
        die "player${RACE}.trn already exists; The Q would skip this race (use -f to run anyway)"
    fi
}

run_q() {
    local rc=0
    echo "== The Q: race $RACE in $GAME_DIR"
    SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy \
    timeout "$TIMEOUT" "$DOSBOX" -conf "$DOSBOX_CONF" \
        -c "mount c \"$GAME_DIR\"" -c "c:" \
        -c "Q.EXE .\\ $RACE" -c "exit" || rc=$?
    echo "== Q/DOSBox exit status: $rc"
    if [ -f "$GAME_DIR/Q.LOG" ]; then
        tail -n 12 "$GAME_DIR/Q.LOG"
    else
        warn "Q.LOG was not created"
    fi
    if [ -n "$(find_one "player${RACE}.qm")" ]; then
        echo "Q memory: $(basename "$(find_one "player${RACE}.qm")")"
    fi
    return "$rc"
}

install_auxhost() {
    if [ -f "$GAME_DIR/AUXHOST1.INI" ]; then
        cp -f "$GAME_DIR/AUXHOST1.INI" "$GAME_DIR/AUXHOST1.INI.bak"
        warn "existing AUXHOST1.INI backed up to AUXHOST1.INI.bak"
    fi
    printf '%s --auxhost-run -r %s\n' "$SELF" "$RACE" > "$GAME_DIR/AUXHOST1.INI"
    echo "== AUXHOST1.INI:"
    cat "$GAME_DIR/AUXHOST1.INI"
}

run_phost() {
    [ -x "$PHOST" ] || die "PHost not executable: $PHOST"
    echo "== PHost: $PHOST -k . . (in $GAME_DIR)"
    local rc=0
    ( cd "$GAME_DIR" && "$PHOST" -k . . ) 2>&1 | tee "$GAME_DIR/phost-q-run.log" || rc=$?
    echo "== PHost exit status: $rc"
    if [ -f "$GAME_DIR/host.log" ]; then
        tail -n 5 "$GAME_DIR/host.log"
    fi
    return "$rc"
}

install_q
check_race

case "$MODE" in
    run)         run_q ;;
    auxhost)     install_auxhost ;;
    phost)       install_auxhost; run_phost ;;
    auxhost-run) run_q ;;
esac
