#!/usr/bin/env bash
# Speak a short message through a local neural TTS voice (piper).
#
# Usage:
#   scripts/say.sh "Максим, задача завершена"
#   scripts/say.sh --wait "..."          # block until finished (default: background)
#   scripts/say.sh --voice denis "..."   # male voice (default: irina)
#   scripts/say.sh --lang en "done"      # other language, spd-say fallback only
#   scripts/say.sh --cue attention "..." # short sound cue before the phrase
#   scripts/say.sh --cue done --cue-only # only the sound, no speech
#
# Used by the workflow rules in ~/.config/opencode/AGENTS.md: announce task
# completion, agent start/finish and "please answer the questions".
#
# piper gives intelligible Russian; espeak-ng via speech-dispatcher is kept
# only as a fallback when piper or its voice model is missing.  Output is
# never allowed to fail the caller: with no synthesizer the message is
# silently dropped (a log line goes to stderr only when VPA_SAY_DEBUG=1).
set -u

wait_flag=0
voice="${VPA_SAY_VOICE:-irina}"
lang="${VPA_SAY_LANG:-ru}"
rate="${VPA_SAY_RATE:-10}"
cue=""
cue_only=0

while (( $# )); do
    case "$1" in
        -w|--wait)  wait_flag=1; shift ;;
        --voice|-v) voice="${2:?--voice needs a value}"; shift 2 ;;
        --lang)     lang="${2:?--lang needs a value}"; shift 2 ;;
        --rate)     rate="${2:?--rate needs a value}"; shift 2 ;;
        --cue)      cue="${2:?--cue needs a value}"; shift 2 ;;
        --cue-only) cue_only=1; shift ;;
        --) shift; break ;;
        -h|--help)
            sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *)
            break ;;
    esac
done

text="$*"
if [[ -z "${text//[[:space:]]/}" && -z "$cue" ]]; then
    exit 0
fi

debug() {
    [[ "${VPA_SAY_DEBUG:-0}" == "1" ]] && echo "say: $*" >&2
    return 0
}

piper_bin="${PIPER_BIN:-$HOME/.local/share/piper-venv/bin/piper}"
voices_dir="${PIPER_VOICES_DIR:-$HOME/.local/share/piper-voices}"
model="$voices_dir/${lang}_${lang^^}-${voice}-medium.onnx"

player=""
for candidate in paplay pw-play aplay ffplay; do
    if command -v "$candidate" >/dev/null 2>&1; then
        player="$candidate"
        break
    fi
done

play_wav() {
    case "$player" in
        paplay|pw-play|aplay) "$player" "$1" ;;
        ffplay) ffplay -nodisp -autoexit -loglevel quiet "$1" ;;
        *) return 1 ;;
    esac
}

speak_piper() {
    local wav
    wav="$(mktemp --suffix=.wav "${TMPDIR:-/tmp}/vpa-say-XXXXXX")" || return 1
    trap 'rm -f "$wav"' EXIT
    printf '%s\n' "$text" | "$piper_bin" -m "$model" -f "$wav" \
        >/dev/null 2>&1 || { debug "piper failed"; return 1; }
    [[ -s "$wav" ]] || { debug "piper produced no audio"; return 1; }
    play_wav "$wav" >/dev/null 2>&1 || { debug "playback failed"; return 1; }
    rm -f "$wav"
    trap - EXIT
    return 0
}

#: Short WAV signal for the event (attention/agent/agent-done/question/done/error).
sound_dir="${VPA_SOUNDS_DIR:-$HOME/.local/share/vpa-sounds}"
play_cue() {
    [[ -n "$cue" ]] || return 0
    local wav="$sound_dir/${cue}.wav"
    if [[ ! -f "$wav" ]]; then
        debug "no cue file: $wav"
        return 0
    fi
    play_wav "$wav" >/dev/null 2>&1 || debug "cue playback failed"
    return 0
}

speak_spd() {
    command -v spd-say >/dev/null 2>&1 || { debug "spd-say not installed"; return 1; }
    if ! systemctl --user is-active --quiet speech-dispatcher 2>/dev/null; then
        systemctl --user start speech-dispatcher 2>/dev/null || true
    fi
    timeout 60 spd-say -l "$lang" -r "$rate" -o espeak-ng -w -- "$text" \
        >/dev/null 2>&1 || true
    return 0
}

run() {
    if [[ -x "$piper_bin" && -s "$model" && -n "$player" ]]; then
        speak_piper && return 0
        debug "falling back to spd-say"
    fi
    speak_spd
}

# The cue is short (<= 3 s) and plays synchronously so it always precedes
# the phrase; the speech itself stays in the background.
play_cue
if (( cue_only )) || [[ -z "${text//[[:space:]]/}" ]]; then
    exit 0
fi
if (( wait_flag )); then
    run
else
    ( run & ) >/dev/null 2>&1
fi
exit 0
