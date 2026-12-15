#!/usr/bin/env bash
# vpa_open_db.sh - open a VPA database from a file manager.
#
# Double Commander calls this script when Enter/double-click is pressed on a
# *.db file.  For VPA1.DB … VPA11.DB it starts the client with the matching
# race and the directory that holds the database.  Archives under
# arena/matches/ are copied to tmpfs first (VPA writes INI/TRN/DB and must not
# mutate the archive).  Any other *.db falls back to the desktop opener.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

if [[ $# -lt 1 ]]; then
    echo "usage: vpa_open_db.sh <file.db>" >&2
    exit 2
fi

db="$(realpath -- "$1")"
name="$(basename -- "$db")"
lower="${name,,}"

# Double Commander may be started outside a login shell, where
# ~/.local/bin is not on PATH.  Use the known wrapper location as fallback.
vpa_cmd="${VPA_WRAPPER:-$(command -v vpa || true)}"
if [[ -z "$vpa_cmd" && -x "$HOME/.local/bin/vpa" ]]; then
    vpa_cmd="$HOME/.local/bin/vpa"
fi

if [[ "$lower" =~ ^vpa([0-9]{1,2})\.db$ ]]; then
    race="${BASH_REMATCH[1]}"
    if (( race < 1 || race > 11 )); then
        echo "vpa_open_db: $name is not a race database (1..11)" >&2
        exit 2
    fi
    dir="$(dirname -- "$db")"

    if ! find "$dir" -maxdepth 1 -iname PLANET.NM -print -quit | grep -q .; then
        cat >&2 <<EOF
vpa_open_db: в каталоге нет PLANET.NM: $dir

VPA1.DB — это база клиента, а не каталог игры. Положите её рядом с
PLANET.NM, GENx.DAT и PLAYERx.RST (в архивах арены это каталог vpa/).
EOF
        exit 2
    fi

    # VPA updates the database and writes INIs/TRN: never do that inside an
    # archive.  The launcher copies the directory to the noswap RAM disk.
    dir_real="$(realpath -- "$dir")"
    case "$dir_real" in
        "$ROOT"/arena/matches/*/vpa)
            exec "$ROOT/scripts/open_arena_vpa.sh" \
                "$(dirname -- "$dir_real")" "$race"
            ;;
    esac

    # The wrapper recognises a VPAx.DB argument and opens its parent
    # directory, also checking that the race matches the file name.
    if [[ -z "$vpa_cmd" ]]; then
        echo "vpa_open_db: VPA wrapper not found (set VPA_WRAPPER)" >&2
        exit 127
    fi
    # VPA is console-only: a file manager has no terminal, so always use the
    # terminal launcher (it execs directly when a tty is present).
    export VPA_LOCK_KEY="$(realpath -- "$dir")-race$race"
    exec "$ROOT/scripts/vpa_terminal.sh" "$race" "$dir"
fi

# Not a VPA database: keep the previous desktop behaviour for other .db
# files instead of hijacking every SQLite/Paradox database.
if command -v xdg-open >/dev/null 2>&1; then
    exec xdg-open "$db"
elif command -v gio >/dev/null 2>&1; then
    exec gio open "$db"
else
    echo "vpa_open_db: $name is not a VPA database and no opener is available" >&2
    exit 2
fi
