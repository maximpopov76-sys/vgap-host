#!/usr/bin/env bash
# Full acceptance check: master a universe, run 10 turns, validate files.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

GAME_DIR="${1:-/tmp/vgap_verify_$$}"
TURNS="${2:-10}"

echo "==> cleaning $GAME_DIR"
rm -rf "$GAME_DIR"

echo "==> creating universe"
python3 -m vgap_host --log host_vgap.log create --dir "$GAME_DIR" --seed 42 --force

echo "==> running $TURNS turns"
python3 -m vgap_host --log host_vgap.log run-turns --dir "$GAME_DIR" --turns "$TURNS"

echo "==> validating"
python3 -m vgap_host --log host_vgap.log check --dir "$GAME_DIR" --expect-turn "$TURNS"

echo "==> status"
python3 -m vgap_host --log host_vgap.log status --dir "$GAME_DIR"

echo "PASS: $GAME_DIR advanced to turn $TURNS"
