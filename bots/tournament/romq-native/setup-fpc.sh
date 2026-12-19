#!/usr/bin/env bash
#
# setup-fpc.sh - install a local Free Pascal compiler without root.
#
# Downloads the Debian/Ubuntu FPC packages with "apt-get download", extracts
# them with dpkg-deb into a private prefix and creates a small "fpc" wrapper
# that knows where the unit files live.
#
# Usage: setup-fpc.sh [PREFIX]
#   PREFIX defaults to $HOME/.local/share/romulus-native/fpc
#
# Requirements: apt metadata for the FPC packages, network access, dpkg-deb,
# and a normal binutils toolchain (as, ld) for linking.

set -euo pipefail

PREFIX=${1:-$HOME/.local/share/romulus-native/fpc}
DEBS="$PREFIX/debs"
ROOT="$PREFIX/root"
BIN="$PREFIX/bin"

log() { printf '[fpc-setup] %s\n' "$*" >&2; }
die() { printf '[fpc-setup] ERROR: %s\n' "$*" >&2; exit 1; }

command -v apt-get >/dev/null 2>&1 || die "apt-get not found"
command -v dpkg-deb >/dev/null 2>&1 || die "dpkg-deb not found"

# Resolve a metapackage (e.g. fp-compiler) to the real versioned package.
resolve() {
  apt-cache depends "$1" 2>/dev/null \
    | awk '/Depends:/{print $2}' \
    | grep -E "^$1-" | head -1
}

PKGS=()
for meta in fp-compiler fp-units-rtl fp-units-base; do
  real=$(resolve "$meta" || true)
  [ -n "$real" ] || real=$meta
  PKGS+=("$real")
done

log "packages: ${PKGS[*]}"
mkdir -p "$DEBS" "$ROOT" "$BIN"
(
  cd "$DEBS"
  apt-get download "${PKGS[@]}"
)
for deb in "$DEBS"/*.deb; do
  dpkg-deb -x "$deb" "$ROOT"
done

PPC=$(ls "$ROOT"/usr/bin/ppcx64* 2>/dev/null | head -1)
[ -n "$PPC" ] || die "ppcx64 not found after extraction"
UNITS=$(find "$ROOT" -type d -path '*/units/x86_64-linux' | head -1)
[ -n "$UNITS" ] || die "FPC units directory not found"

FU=""
for d in "$UNITS"/*; do
  [ -d "$d" ] && FU="$FU -Fu$d"
done

cat > "$BIN/fpc" <<EOF
#!/usr/bin/env bash
exec "$PPC" -n$FU "\$@"
EOF
chmod +x "$BIN/fpc"

log "installed FPC wrapper: $BIN/fpc"
"$BIN/fpc" -iV >&2
