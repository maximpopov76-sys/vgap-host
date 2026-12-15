#!/usr/bin/env bash
# vpa_terminal.sh - run the console VPA client in a terminal window.
#
# VPA is a text-mode (console) program: it writes the galaxy UI to stdout and
# reads keys from stdin.  Started from a file manager it has no terminal, so
# it keeps running with no visible window - exactly the "nothing happens"
# symptom when a database is opened from Double Commander.  This helper
# starts (or reuses) a graphical terminal and runs VPA inside it.
#
# Usage:
#     scripts/vpa_terminal.sh <race> <game-directory> [vpa options...]
#
# When stdout/stderr already is a terminal, VPA is exec'ed directly, so the
# script is safe to call from a shell.  VPA_LOCK_KEY can name the lock (for
# example ``<match>-race<race>``) so the same galaxy cannot be opened twice.
set -euo pipefail

if [[ $# -lt 2 ]]; then
    echo "usage: vpa_terminal.sh <race> <game-directory> [vpa options...]" >&2
    exit 2
fi

race="$1"
dir="$(realpath -- "$2")"
shift 2
extra=("$@")

vpa_cmd="${VPA_WRAPPER:-$(command -v vpa || true)}"
if [[ -z "$vpa_cmd" && -x "$HOME/.local/bin/vpa" ]]; then
    vpa_cmd="$HOME/.local/bin/vpa"
fi
if [[ -z "$vpa_cmd" ]]; then
    echo "vpa_terminal: 'vpa' wrapper not found (set VPA_WRAPPER)" >&2
    exit 127
fi
vpa_cmd="$(realpath -- "$vpa_cmd")"

# One client per galaxy/race: pressing Enter twice in a file manager must not
# spawn copies, and every copy writes its own VPADATx.INI/TRN files.
lock_key="${VPA_LOCK_KEY:-$dir-race$race}"
lock_dir="${XDG_RUNTIME_DIR:-/tmp}/vpa-open-locks"
mkdir -p -- "$lock_dir" 2>/dev/null || lock_dir="/tmp"
lock_file="$lock_dir/$(printf '%s' "$lock_key" | md5sum | cut -c1-16).lock"
exec 9>"$lock_file"
if ! flock -n 9; then
    msg="VPA: раса $race уже открыта ($lock_key)"
    echo "vpa_terminal: $msg" >&2
    command -v notify-send >/dev/null 2>&1 && \
        notify-send -a VPA "VPA" "$msg" >/dev/null 2>&1 || true
    exit 0
fi

# Inside a terminal VPA can use it directly.
if [[ -t 0 && -t 1 ]]; then
    exec "$vpa_cmd" "$race" "$dir" "${extra[@]}"
fi

title="VPA — раса $race — $(basename -- "$dir")"
runner="$(mktemp --suffix=.sh "${TMPDIR:-/tmp}/vpa-run-XXXXXX")"
done_file="$(mktemp -u "${TMPDIR:-/tmp}/vpa-done-XXXXXX")"
cleanup_runner() { rm -f -- "$runner"; }
trap cleanup_runner EXIT
{
    printf '#!/usr/bin/env bash\n'
    printf 'rm -f -- %q\n' "$runner"
    # The caller waits for this marker instead of relying on terminal
    # process lifetime: gnome-terminal --wait returns immediately when its
    # DBus server is already running.
    printf 'trap %q EXIT\n' ": > $(printf '%q' "$done_file")"
    printf 'export TERM=xterm-256color\n'
    printf '%q %q %q' "$vpa_cmd" "$race" "$dir"
    if (( ${#extra[@]} )); then
        printf ' %q' "${extra[@]}"
    fi
    printf '\n'
    printf 'rc=$?\n'
    printf 'if (( rc != 0 )); then\n'
    printf '    echo\n'
    printf '    echo "VPA завершился с кодом $rc"\n'
    printf '    read -r -p "Нажмите Enter, чтобы закрыть..." _ || true\n'
    printf 'fi\n'
} > "$runner"
chmod +x "$runner"

# GNOME Terminal on Mint/Cinnamon (x-terminal-emulator).  Its --wait option
# returns immediately when the server is already running, so the FIFO above
# is used instead of relying on process lifetime.
if command -v gnome-terminal >/dev/null 2>&1; then
    gnome-terminal --window --geometry=160x48 --title="$title" \
        -- bash "$runner" >/dev/null 2>&1 &
elif command -v konsole >/dev/null 2>&1; then
    konsole --nofork --hold -p tabtitle="$title" -e bash "$runner" \
        >/dev/null 2>&1 &
elif command -v x-terminal-emulator >/dev/null 2>&1; then
    x-terminal-emulator -e bash "$runner" >/dev/null 2>&1 &
else
    echo "vpa_terminal: no terminal emulator found (install gnome-terminal)" >&2
    echo "  запустите вручную: $vpa_cmd $race $dir" >&2
    command -v notify-send >/dev/null 2>&1 && \
        notify-send -a VPA "VPA" "Нет терминала: $vpa_cmd $race $dir" >/dev/null 2>&1 || true
    exit 127
fi

# Wait until the terminal has actually started the runner.  A missing window
# (broken DBus, no display) must not leave the caller blocked forever.
for _ in $(seq 1 75); do
    [[ ! -e "$runner" ]] && break
    sleep 0.2
done
if [[ -e "$runner" ]]; then
    echo "vpa_terminal: terminal did not start VPA (no DISPLAY/DBus?)" >&2
    command -v notify-send >/dev/null 2>&1 && \
        notify-send -a VPA "VPA" "Не удалось открыть терминал" >/dev/null 2>&1 || true
    exit 1
fi

# Blocks until VPA (or its terminal) exits and writes the marker.
while [[ ! -e "$done_file" ]]; do
    sleep 1
done
rm -f -- "$done_file"
