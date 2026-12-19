#!/usr/bin/env bash
# open_arena_vpa.sh - open an archived arena match in VPA without mutating it.
#
# VPA writes VPADATx.INI, PLAYERx.TRN and updates VPAx.DB inside the game
# directory, so the archive itself must stay read-only.  This launcher
# copies the archive's ready-to-run ``vpa/`` directory (all race databases,
# PLANET.NM and the final RSTs) to the RAM disk and starts the client there.
#
# Usage:
#     scripts/open_arena_vpa.sh <match> <race> [vpa options...]
#
# <match> is either an id under arena/matches/ or a path to a match /
# its ``vpa`` directory.  Examples:
#
#     scripts/open_arena_vpa.sh s418-t50-self-r1-6-std 1
#     scripts/open_arena_vpa.sh arena/matches/s418-t50-self-r1-6-std 7 /B
#     VPA_GRAPH_BACKEND=dummy scripts/open_arena_vpa.sh s418... 11 /B
#
# The temporary copy is removed on exit.  Set VPA_KEEP_COPY=1 to keep it
# (the path is printed); VGAP_VIEW_DIR overrides the copy location.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"

usage() {
    cat >&2 <<'EOF'
usage: open_arena_vpa.sh <match> <race> [vpa options...]

  <match>  match id under arena/matches/ (e.g. s418-t50-self-r1-6-std)
           or a path to the match / its vpa directory
  <race>   1..11, selects VPA<race>.DB

The archive is copied to tmpfs first: VPA updates its database and writes
PLAYERx.TRN, so opening it in place would change the archive.
EOF
}

if [[ $# -lt 2 ]]; then
    usage
    exit 2
fi

match_arg="$1"
race="$2"
shift 2

if [[ ! "$race" =~ ^[0-9]+$ ]] || (( race < 1 || race > 11 )); then
    echo "open_arena_vpa: race must be 1..11, got '$race'" >&2
    exit 2
fi

resolve_match() {
    local candidate="$1"
    if [[ -d "$candidate" ]]; then
        realpath -- "$candidate"
    elif [[ -d "$ROOT/arena/matches/$candidate" ]]; then
        realpath -- "$ROOT/arena/matches/$candidate"
    else
        return 1
    fi
}

match="$(resolve_match "$match_arg")" || {
    echo "open_arena_vpa: match not found: $match_arg" >&2
    echo "  looked in '.' and '$ROOT/arena/matches'" >&2
    exit 2
}

# Accept the archive's vpa/ directory itself (the web Viewer selects a DB
# there): the match is its parent, and its id is used for the lock and the
# copy name instead of the generic "vpa".
if [[ ! -f "$match/match.json" && -f "$match/../match.json" && -d "$match/../vpa" ]]; then
    match="$(realpath -- "$match/..")"
fi

if [[ -d "$match/vpa" ]]; then
    source="$match/vpa"
elif find "$match" -maxdepth 1 -iname "VPA${race}.DB" -print -quit | grep -q .      || find "$match" -maxdepth 1 -iname "VPA1.DB" -print -quit | grep -q .; then
    source="$match"
else
    echo "open_arena_vpa: $match has no vpa/ directory and no VPA${race}.DB or VPA1.DB" >&2
    exit 2
fi

if ! find "$source" -maxdepth 1 -iname "VPA${race}.DB" -print -quit | grep -q .; then
    if ! find "$source" -maxdepth 1 -iname "VPA1.DB" -print -quit | grep -q .; then
        echo "open_arena_vpa: $source has no VPA${race}.DB and no VPA1.DB fallback" >&2
        echo "  available:" >&2
        ls "$source" | grep -iE '^vpa[0-9]+\.db$' | sed 's/^/    /' >&2 || true
        exit 2
    fi
fi
if ! find "$source" -maxdepth 1 -iname PLANET.NM -print -quit | grep -q .; then
    echo "open_arena_vpa: $source has no PLANET.NM; VPA cannot start" >&2
    exit 2
fi

vpa_cmd="${VPA_WRAPPER:-$(command -v vpa || true)}"
if [[ -z "$vpa_cmd" && -x "$HOME/.local/bin/vpa" ]]; then
    vpa_cmd="$HOME/.local/bin/vpa"
fi
if [[ -z "$vpa_cmd" ]]; then
    echo "open_arena_vpa: 'vpa' wrapper is not on PATH" >&2
    echo "  expected ~/.local/bin/vpa (see arena/README.md)" >&2
    exit 127
fi

view_root="${VGAP_VIEW_DIR:-/mnt/vgap-arena-ram/vgap-view}"
if ! mkdir -p -- "$view_root" 2>/dev/null; then
    echo "open_arena_vpa: cannot create $view_root; set VGAP_VIEW_DIR" >&2
    exit 2
fi

name="$(basename -- "$match")"
view="$(mktemp -d "$view_root/${name}-race${race}-XXXXXX")"
cleanup() {
    if [[ "${VPA_KEEP_COPY:-0}" == "1" ]]; then
        echo "open_arena_vpa: copy kept at $view" >&2
    else
        rm -rf -- "$view"
    fi
}
trap cleanup EXIT

cp -a -- "$source/." "$view/"
if ! find "$view" -maxdepth 1 -iname "VPA${race}.DB" -print -quit | grep -q .; then
    vpa1_src="$(find "$view" -maxdepth 1 -iname "VPA1.DB" -print -quit || true)"
    if [[ -n "$vpa1_src" ]]; then
        cp -- "$vpa1_src" "$view/VPA${race}.DB"
        echo "open_arena_vpa: VPA1.DB -> VPA${race}.DB (race ${race})" >&2
    else
        echo "open_arena_vpa: $view has no VPA${race}.DB and no VPA1.DB fallback" >&2
        exit 2
    fi
fi
echo "open_arena_vpa: $source -> $view (VPA${race}.DB)" >&2

# Old arena archives can contain raw RSTs whose stamp/password differ from the
# replayed GEN state; normalize the RAM copy (never the archive) so VPA opens
# without "New RST"/"Fed password" prompts.
vpa_prep_python=""
if [[ -x "$ROOT/.venv/bin/python" ]]; then
    vpa_prep_python="$ROOT/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
    vpa_prep_python="$(command -v python3)"
fi
if [[ -n "$vpa_prep_python" ]]; then
    if ! PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}" \
        "$vpa_prep_python" -m bots.tools.vpa_prepare "$view" >&2; then
        echo "open_arena_vpa: warning: VPA view prep failed; VPA may prompt for RST/password" >&2
    fi
else
    echo "open_arena_vpa: warning: python not found for VPA view prep; VPA may prompt for RST/password" >&2
fi

# VPA is a console application: from a file manager there is no terminal, so
# it would run invisibly.  A shell invocation keeps the direct path.
export VPA_LOCK_KEY="$name-race$race"
if [[ -t 0 && -t 1 && "${VPA_TERMINAL:-auto}" != "1" ]]; then
    # The wrapper handles PATH/cwd and validates the game directory.  VPA
    # still writes INIs/TRN/database into $view, which is why it is a copy.
    "$vpa_cmd" "$race" "$view" "$@"
else
    "$ROOT/scripts/vpa_terminal.sh" "$race" "$view" "$@"
fi
