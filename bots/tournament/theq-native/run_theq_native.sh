#!/bin/sh
# Native The Q launcher for the arena seat.
#
# Usage: run_theq_native.sh -g GAME_DIR -s SANDBOX -r RACES [-k]
#                          [-f FIZZ] [--script PATH]
#
#   -g DIR        game directory (staging copy with the HOST files)
#   -s DIR        sandbox/work directory for PLAYERn.QM and PLAYERn.TRN
#   -r LIST       races to play, comma separated (e.g. 1,2,10)
#   -k            keep the existing PLAYERn.QM in the sandbox
#   -f, --fizz    FIZZ.BIN for the TRN footer (default: zeroed block)
#   --script      Q script module (default: $THEQ_SCRIPT or QPLAYER.Q)
#   -h, --help    this text
#
# Exit status is the runner's exit status.
set -u

usage() {
    sed -n '2,15p' "$0" | sed 's/^# \{0,1\}//'
}

GAME=
SANDBOX=
RACES=
KEEP=0
FIZZ=
SCRIPT=

while [ $# -gt 0 ]; do
    case "$1" in
        -g)
            [ $# -ge 2 ] || { echo "missing argument for -g" >&2; exit 2; }
            GAME=$2; shift 2 ;;
        -s)
            [ $# -ge 2 ] || { echo "missing argument for -s" >&2; exit 2; }
            SANDBOX=$2; shift 2 ;;
        -r)
            [ $# -ge 2 ] || { echo "missing argument for -r" >&2; exit 2; }
            RACES=$2; shift 2 ;;
        -k)
            KEEP=1; shift ;;
        -f|--fizz)
            [ $# -ge 2 ] || { echo "missing argument for $1" >&2; exit 2; }
            FIZZ=$2; shift 2 ;;
        --script)
            [ $# -ge 2 ] || { echo "missing argument for --script" >&2; exit 2; }
            SCRIPT=$2; shift 2 ;;
        -h|--help)
            usage; exit 0 ;;
        *)
            echo "unknown option: $1" >&2
            usage >&2
            exit 2 ;;
    esac
done

if [ -z "$GAME" ] || [ -z "$SANDBOX" ] || [ -z "$RACES" ]; then
    echo "-g, -s and -r are required" >&2
    usage >&2
    exit 2
fi

ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../../.." && pwd)
PYTHON=$ROOT/.venv/bin/python
[ -x "$PYTHON" ] || PYTHON=python3
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

set -- "$PYTHON" -m bots.tournament.theq_native.runner \
    --game "$GAME" --sandbox "$SANDBOX" --races "$RACES"
[ "$KEEP" = 1 ] && set -- "$@" --keep
[ -n "$FIZZ" ] && set -- "$@" --fizz "$FIZZ"
[ -n "$SCRIPT" ] && set -- "$@" --script "$SCRIPT"
exec "$@"
