#!/usr/bin/env bash
# install_dos_RE_tools.sh -- install the tooling used to reverse engineer
# The Q DOS binaries and port them to Python.
#
# Target host: Ubuntu 24.04 (user max).  The script is idempotent: running it
# again only installs what is missing and updates existing checkouts.
#
# What it sets up
#   * apt: openjdk-25-jdk-headless, dosbox-x, radare2, git, curl, unzip,
#          python3-pip, strace, ca-certificates
#   * Ghidra 12.2 PUBLIC (pinned URL, size and sha256) in $DOS_RE_TOOLS
#   * a ghidra-headless wrapper and an env.sh that pins JAVA_HOME to Java 25
#   * the GhidraDosToolbox checkout
#   * capstone, unicorn and r2pipe in $DOS_RE_TOOLS/pydeps
#
# Ghidra 12.2 requires Java 25.  The wrapper and env.sh pin JAVA_HOME for
# Ghidra instead of relying on the system default `java` (installing the JDK
# package can still update Debian's java alternatives).
#
# Usage: ./install_dos_RE_tools.sh [--check] [--force] [--no-apt]
#
# The Ghidra zip is cached in $TOOLS_DIR/.cache (disk-backed); short-lived
# pip/git temporary files stay under /tmp.
set -euo pipefail

# ---------------------------------------------------------------------------
# Configuration (override with environment variables where noted)
# ---------------------------------------------------------------------------
TOOLS_DIR="${DOS_RE_TOOLS:-${HOME:?HOME is not set}/tools/dos_re}"
TMP_ROOT="${DOS_RE_TMPDIR:-/tmp/opencode/dos_re_tools}"

GHIDRA_VERSION="12.2"
GHIDRA_DIR_NAME="ghidra_12.2_PUBLIC"
GHIDRA_ZIP_NAME="ghidra_12.2_PUBLIC_20261016.zip"
GHIDRA_URL="https://github.com/NationalSecurityAgency/ghidra/releases/download/Ghidra_12.2_build/${GHIDRA_ZIP_NAME}"
GHIDRA_SIZE="569712708"
GHIDRA_SHA256="2c2cd776db3c1f6a097ba418922378ac3649cadd5e844a6f5f088ae628a7be67"
GHIDRA_CACHE_DIR="${GHIDRA_CACHE_DIR:-${TOOLS_DIR}/.cache}"
GHIDRA_ZIP_PATH="${GHIDRA_ZIP:-${GHIDRA_CACHE_DIR}/${GHIDRA_ZIP_NAME}}"

TOOLBOX_URL="https://github.com/Gravelbones/GhidraDosToolbox.git"
TOOLBOX_DIR_NAME="GhidraDosToolbox"

APT_PACKAGES=(
    openjdk-25-jdk-headless
    dosbox-x
    radare2
    git
    curl
    unzip
    python3-pip
    strace
    ca-certificates
)
PY_DEPS=(capstone unicorn r2pipe)

MODE="install"   # install | check
FORCE=0
DO_APT=1
FAILURES=0
SUDO=()

# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
log()  { printf '==> %s\n' "$*"; }
warn() { printf 'warning: %s\n' "$*" >&2; }
die()  { printf 'error: %s\n' "$*" >&2; exit 1; }

section() { printf '\n--- %s ---\n' "$*"; }
ok()      { printf '  [ok]      %s\n' "$*"; }
miss()    { printf '  [missing] %s\n' "$*"; FAILURES=$((FAILURES + 1)); }

usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

Install/verify the tools needed for The Q DOS reverse engineering and Python
port: Ghidra 12.2, radare2, dosbox-x, Java 25, GhidraDosToolbox and Python
deps (capstone, unicorn, r2pipe).

Options:
  --check    Do not install or modify anything; only verify and report.
  --force    Re-download/re-extract Ghidra (an explicit GHIDRA_ZIP is kept)
             and hard-update GhidraDosToolbox.
  --no-apt   Skip apt package installation (useful in containers).
  -h, --help Show this help and exit.

Environment:
  DOS_RE_TOOLS   Persistent tools directory (default: \$HOME/tools/dos_re).
  DOS_RE_TMPDIR  Temporary directory for pip/git, must be under /tmp
                 (default: /tmp/opencode/dos_re_tools).
  GHIDRA_CACHE_DIR  Cache for the Ghidra zip (default: \$DOS_RE_TOOLS/.cache).
  GHIDRA_ZIP     Use an already downloaded Ghidra zip instead of downloading.
  GHIDRA_JAVA_HOME  Java used by the ghidra-headless wrapper (default: Java 25).

After installation, use the tools in a shell with:
  source "$TOOLS_DIR/env.sh"
  "$TOOLS_DIR/bin/ghidra-headless" -help

Ghidra 12.2 requires Java 25.  The wrapper pins JAVA_HOME for Ghidra without
changing the system-wide default java.
EOF
}

first_line() { "$@" 2>&1 | head -n 1 || true; }

host_info() {
    if [[ -r /etc/os-release ]]; then
        # shellcheck disable=SC1091
        ( . /etc/os-release; printf '%s' "${PRETTY_NAME:-unknown}" )
    else
        printf 'unknown'
    fi
}

require_cmd() {
    command -v "$1" >/dev/null 2>&1 || \
        die "required command '$1' not found (install apt packages, or drop --no-apt)"
}

package_installed() {
    local pkg="$1" status=""
    command -v dpkg-query >/dev/null 2>&1 || return 1
    status="$(dpkg-query -W -f='${Status}' "$pkg" 2>/dev/null)" || return 1
    [[ "$status" == "install ok installed" ]]
}

apt_candidate() {
    command -v apt-cache >/dev/null 2>&1 || return 0
    # LC_ALL=C keeps the "Candidate:" label in English on localized systems.
    # "|| true" avoids pipefail/SIGPIPE noise when awk exits after the match.
    LC_ALL=C apt-cache policy "$1" 2>/dev/null \
        | awk '/Candidate:/ {print $2; exit}' || true
}

find_java25_home() {
    local candidate
    for candidate in /usr/lib/jvm/java-25-openjdk-amd64 /usr/lib/jvm/java-25-openjdk; do
        if [[ -x "$candidate/bin/java" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    for candidate in /usr/lib/jvm/java-25-openjdk*; do
        if [[ -x "$candidate/bin/java" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------
while (($#)); do
    case "$1" in
        --check) MODE="check" ;;
        --force) FORCE=1 ;;
        --no-apt) DO_APT=0 ;;
        -h|--help) usage; exit 0 ;;
        --) shift; break ;;
        *) die "unknown option: $1 (try --help)" ;;
    esac
    shift
done

# ---------------------------------------------------------------------------
# apt / sudo
# ---------------------------------------------------------------------------
as_root() {
    if ((${#SUDO[@]})); then
        "${SUDO[@]}" "$@"
    else
        "$@"
    fi
}

setup_sudo() {
    if ((EUID == 0)); then
        SUDO=()
        return 0
    fi
    command -v sudo >/dev/null 2>&1 || \
        die "sudo not found and not running as root; install packages manually or run as root"
    if sudo -n true 2>/dev/null; then
        SUDO=(sudo)
        return 0
    fi
    if [[ -t 0 && -t 1 ]]; then
        SUDO=(sudo)
        return 0
    fi
    die "sudo needs a password but there is no TTY; run this in an interactive terminal or as root"
}

install_apt_packages() {
    section "APT packages"
    local pkg
    local -a missing=()
    for pkg in "${APT_PACKAGES[@]}"; do
        package_installed "$pkg" || missing+=("$pkg")
    done
    if ((${#missing[@]} == 0)); then
        log "all apt packages already installed"
        return 0
    fi
    command -v apt-get >/dev/null 2>&1 || die "apt-get not found; this script targets Ubuntu 24.04"
    setup_sudo
    log "installing: ${missing[*]}"
    as_root apt-get update
    as_root env DEBIAN_FRONTEND=noninteractive \
        apt-get install -y --no-install-recommends "${missing[@]}"
    log "apt packages installed"
}

# ---------------------------------------------------------------------------
# Ghidra
# ---------------------------------------------------------------------------
ensure_tmp_root() {
    case "$TMP_ROOT" in
        /tmp|/tmp/*) ;;
        *) die "DOS_RE_TMPDIR must be under /tmp (got: $TMP_ROOT)" ;;
    esac
    mkdir -p "$TMP_ROOT"
    # Keep any tool-created temporary files (pip, git, ...) on tmpfs too.
    export TMPDIR="$TMP_ROOT"
}

download_ghidra() {
    local zip="$1"
    local part="${zip}.part"
    log "downloading Ghidra ${GHIDRA_VERSION} (~$((GHIDRA_SIZE / 1024 / 1024)) MiB)"
    log "  $GHIDRA_URL"
    log "  -> $zip"
    if [[ -s "$part" ]]; then
        if ! curl -fL --retry 3 --retry-delay 2 -C - -o "$part" "$GHIDRA_URL"; then
            warn "could not resume partial download; restarting from scratch"
            rm -f "$part"
            curl -fL --retry 3 --retry-delay 2 -o "$part" "$GHIDRA_URL"
        fi
    else
        curl -fL --retry 3 --retry-delay 2 -o "$part" "$GHIDRA_URL"
    fi
    mv -f "$part" "$zip"
}

is_default_ghidra_zip() {
    # Only clean up zips that we downloaded ourselves, never a GHIDRA_ZIP.
    [[ -z "${GHIDRA_ZIP:-}" && "$1" == "${GHIDRA_CACHE_DIR%/}"/* ]]
}

verify_ghidra_zip() {
    local zip="$1" size sha
    [[ -f "$zip" ]] || die "Ghidra zip not found: $zip"
    size="$(stat -c %s "$zip")"
    if [[ "$size" != "$GHIDRA_SIZE" ]]; then
        if is_default_ghidra_zip "$zip"; then
            rm -f "$zip" "${zip}.part"
        fi
        die "Ghidra zip size mismatch: expected $GHIDRA_SIZE, got $size ($zip)"
    fi
    sha="$(sha256sum "$zip" | awk '{print $1}')"
    if [[ "$sha" != "$GHIDRA_SHA256" ]]; then
        if is_default_ghidra_zip "$zip"; then
            rm -f "$zip" "${zip}.part"
        fi
        die "Ghidra zip sha256 mismatch: expected $GHIDRA_SHA256, got $sha ($zip)"
    fi
    log "Ghidra zip verified (size + sha256)"
}

ensure_ghidra() {
    section "Ghidra ${GHIDRA_VERSION}"
    local ghidra_dir="$TOOLS_DIR/$GHIDRA_DIR_NAME"
    local zip="$GHIDRA_ZIP_PATH"

    if [[ -f "$ghidra_dir/support/analyzeHeadless" && $FORCE -eq 0 ]]; then
        log "Ghidra already present: $ghidra_dir"
        return 0
    fi
    if [[ -d "$ghidra_dir" && $FORCE -eq 0 ]]; then
        die "$ghidra_dir exists but support/analyzeHeadless is missing; rerun with --force"
    fi

    require_cmd curl
    require_cmd unzip

    if [[ -n "${GHIDRA_ZIP:-}" && ! -f "$zip" ]]; then
        die "GHIDRA_ZIP points to a missing file: $zip"
    fi
    if [[ $FORCE -eq 1 ]]; then
        rm -rf "$ghidra_dir"
        if is_default_ghidra_zip "$zip"; then
            rm -f "$zip" "${zip}.part"
        fi
    fi
    if [[ ! -f "$zip" ]]; then
        mkdir -p "$GHIDRA_CACHE_DIR"
        download_ghidra "$zip"
    fi
    verify_ghidra_zip "$zip"

    mkdir -p "$TOOLS_DIR"
    log "extracting into $TOOLS_DIR"
    unzip -q "$zip" -d "$TOOLS_DIR"
    [[ -f "$ghidra_dir/support/analyzeHeadless" ]] || \
        die "extraction finished but $ghidra_dir/support/analyzeHeadless is missing"
    log "Ghidra installed: $ghidra_dir"
}

write_env_and_wrapper() {
    section "Wrapper and environment"
    local env_file="$TOOLS_DIR/env.sh"
    local wrapper="$TOOLS_DIR/bin/ghidra-headless"
    mkdir -p "$TOOLS_DIR/bin"

    {
        echo '# Generated by install_dos_RE_tools.sh -- source this file, do not execute it.'
        echo '# Usage: source "$DOS_RE_TOOLS/env.sh"'
        printf 'export DOS_RE_TOOLS=%q\n' "${DOS_RE_TOOLS:-$TOOLS_DIR}"
        cat <<'EOF'
# Ghidra 12.2 needs Java 25.  Pin it for Ghidra only; the system default
# `java` stays untouched.
if [[ -z "${JAVA_HOME:-}" ]]; then
    for _dos_re_java in /usr/lib/jvm/java-25-openjdk-amd64 /usr/lib/jvm/java-25-openjdk*; do
        if [[ -x "$_dos_re_java/bin/java" ]]; then
            export JAVA_HOME="$_dos_re_java"
            break
        fi
    done
    unset _dos_re_java
fi
export PYTHONPATH="$DOS_RE_TOOLS/pydeps${PYTHONPATH:+:$PYTHONPATH}"
EOF
    } > "$env_file"
    chmod 0644 "$env_file"

    cat > "$wrapper" <<'EOF'
#!/usr/bin/env bash
# Generated by install_dos_RE_tools.sh: run Ghidra headless with Java 25.
set -euo pipefail
here="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
tools_dir="$(dirname -- "$here")"
export DOS_RE_TOOLS="$tools_dir"
if [[ -f "$tools_dir/env.sh" ]]; then
    # shellcheck disable=SC1091
    source "$tools_dir/env.sh"
fi
if [[ -n "${GHIDRA_JAVA_HOME:-}" ]]; then
    export JAVA_HOME="$GHIDRA_JAVA_HOME"
else
    # Prefer Java 25 even if the caller has an older JAVA_HOME exported.
    for _dos_re_java in /usr/lib/jvm/java-25-openjdk-amd64 /usr/lib/jvm/java-25-openjdk*; do
        if [[ -x "$_dos_re_java/bin/java" ]]; then
            export JAVA_HOME="$_dos_re_java"
            break
        fi
    done
    unset _dos_re_java
fi
ghidra_home=""
for _dos_re_ghidra in "$tools_dir"/ghidra_*_PUBLIC; do
    if [[ -f "$_dos_re_ghidra/support/analyzeHeadless" ]]; then
        ghidra_home="$_dos_re_ghidra"
        break
    fi
done
unset _dos_re_ghidra
if [[ -z "$ghidra_home" ]]; then
    echo "error: Ghidra not found under $tools_dir (run install_dos_RE_tools.sh)" >&2
    exit 1
fi
if [[ -z "${JAVA_HOME:-}" ]]; then
    echo "warning: Java 25 not found; Ghidra 12.2 requires Java 25 (set JAVA_HOME)" >&2
fi
exec "$ghidra_home/support/analyzeHeadless" "$@"
EOF
    chmod +x "$wrapper"
    log "wrote $env_file"
    log "wrote $wrapper"
}

# ---------------------------------------------------------------------------
# GhidraDosToolbox
# ---------------------------------------------------------------------------
ensure_toolbox() {
    section "GhidraDosToolbox"
    local dir="$TOOLS_DIR/$TOOLBOX_DIR_NAME"
    require_cmd git

    if [[ -e "$dir" && ! -d "$dir/.git" ]]; then
        if [[ $FORCE -eq 1 ]]; then
            warn "$dir is not a git checkout; removing it because of --force"
            rm -rf "$dir"
        else
            die "$dir exists but is not a git checkout; remove it or rerun with --force"
        fi
    fi

    if [[ -d "$dir/.git" ]]; then
        if [[ $FORCE -eq 1 ]]; then
            log "force-updating $dir"
            git -C "$dir" fetch --prune origin
            if git -C "$dir" rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
                git -C "$dir" reset --hard '@{u}'
            else
                warn "no upstream branch configured for $dir; leaving the checkout as is"
            fi
        else
            log "updating $dir"
            if ! git -C "$dir" pull --ff-only; then
                warn "could not update GhidraDosToolbox (offline?); using the existing checkout"
            fi
        fi
    else
        log "cloning $TOOLBOX_URL"
        mkdir -p "$TOOLS_DIR"
        git clone "$TOOLBOX_URL" "$dir"
    fi
    log "GhidraDosToolbox: $dir"
}

# ---------------------------------------------------------------------------
# Python deps
# ---------------------------------------------------------------------------
install_python_deps() {
    section "Python dependencies"
    local target="$TOOLS_DIR/pydeps"
    ensure_tmp_root
    require_cmd python3
    if ! python3 -m pip --version >/dev/null 2>&1; then
        die "python3 -m pip is not available (install python3-pip)"
    fi
    mkdir -p "$target"
    export PIP_CACHE_DIR="$TMP_ROOT/pip-cache"
    mkdir -p "$PIP_CACHE_DIR"
    log "installing ${PY_DEPS[*]} into $target"
    if ! python3 -m pip install --upgrade --no-warn-script-location \
            --target "$target" "${PY_DEPS[@]}"; then
        warn "pip failed; retrying with --break-system-packages (still installing into $target)"
        python3 -m pip install --upgrade --break-system-packages \
            --no-warn-script-location --target "$target" "${PY_DEPS[@]}"
    fi
    log "Python dependencies installed"
}

# ---------------------------------------------------------------------------
# Status / --check
# ---------------------------------------------------------------------------
print_status() {
    section "Status (tools dir: $TOOLS_DIR)"
    local line pkg candidate java25 ghidra_dir ghidra_version
    local -a extra=()

    line="$(host_info)"
    printf '  host: %s\n' "$line"
    printf '  temp (pip/git): %s\n' "$TMP_ROOT"
    printf '  Ghidra cache:   %s\n' "$GHIDRA_CACHE_DIR"

    for pkg in "${APT_PACKAGES[@]}"; do
        if package_installed "$pkg"; then
            ok "apt: $pkg"
        else
            candidate="$(apt_candidate "$pkg")" || candidate=""
            if [[ -n "$candidate" && "$candidate" != "(none)" ]]; then
                miss "apt: $pkg (candidate $candidate)"
            else
                miss "apt: $pkg (no candidate; run sudo apt-get update)"
            fi
        fi
    done
    extra=(dosbox-x r2)
    for pkg in "${extra[@]}"; do
        if command -v "$pkg" >/dev/null 2>&1; then
            case "$pkg" in
                dosbox-x) line="$(first_line dosbox-x --version)" ;;
                r2)       line="$(first_line r2 -v)" ;;
                *)        line="installed" ;;
            esac
            ok "$pkg: ${line:-installed}"
        else
            miss "$pkg not found in PATH"
        fi
    done

    if command -v java >/dev/null 2>&1; then
        line="$(first_line java -version)"
        ok "java (PATH): ${line:-java}"
    else
        miss "java not found in PATH"
    fi
    if java25="$(find_java25_home)"; then
        line="$(first_line "$java25/bin/java" -version)"
        ok "Java 25 for Ghidra: $java25 (${line:-java})"
    else
        miss "Java 25 not found under /usr/lib/jvm (Ghidra 12.2 needs Java 25)"
    fi

    ghidra_dir="$TOOLS_DIR/$GHIDRA_DIR_NAME"
    if [[ -f "$ghidra_dir/support/analyzeHeadless" ]]; then
        ghidra_version="$(awk -F= '/^application.version=/ {print $2; exit}' \
            "$ghidra_dir/Ghidra/application.properties" 2>/dev/null)" || ghidra_version=""
        ok "Ghidra: $ghidra_dir${ghidra_version:+ (version $ghidra_version)}"
    else
        miss "Ghidra: $ghidra_dir/support/analyzeHeadless missing"
    fi
    if [[ -x "$TOOLS_DIR/bin/ghidra-headless" ]]; then
        ok "wrapper: $TOOLS_DIR/bin/ghidra-headless"
    else
        miss "wrapper: $TOOLS_DIR/bin/ghidra-headless"
    fi
    if [[ -f "$TOOLS_DIR/env.sh" ]]; then
        ok "env: $TOOLS_DIR/env.sh"
    else
        miss "env: $TOOLS_DIR/env.sh"
    fi

    if [[ -d "$TOOLS_DIR/$TOOLBOX_DIR_NAME/.git" ]]; then
        line="$(git -C "$TOOLS_DIR/$TOOLBOX_DIR_NAME" rev-parse --short HEAD 2>/dev/null)" || line="?"
        ok "GhidraDosToolbox: $TOOLS_DIR/$TOOLBOX_DIR_NAME (rev ${line:-?})"
    else
        miss "GhidraDosToolbox: $TOOLS_DIR/$TOOLBOX_DIR_NAME"
    fi

    if line="$(PYTHONPATH="$TOOLS_DIR/pydeps${PYTHONPATH:+:$PYTHONPATH}" python3 -c \
            'from importlib.metadata import version; import capstone, unicorn, r2pipe; print("capstone %s, unicorn %s, r2pipe %s" % (version("capstone"), version("unicorn"), version("r2pipe")))' 2>&1)"; then
        ok "Python deps: $line"
    else
        miss "Python deps (capstone, unicorn, r2pipe) not importable from $TOOLS_DIR/pydeps: $line"
    fi
}

# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
main() {
    log "install_dos_RE_tools.sh (mode: $MODE, force: $FORCE, apt: $DO_APT)"
    log "host: $(host_info)"

    if [[ "$MODE" == "install" ]]; then
        if ((DO_APT)); then
            install_apt_packages
        else
            log "skipping apt package installation (--no-apt)"
        fi
        mkdir -p "$TOOLS_DIR"
        ensure_tmp_root
        ensure_ghidra
        write_env_and_wrapper
        ensure_toolbox
        install_python_deps
        printf '\nTo use the tools:\n  source %q\n  %q -help\n' \
            "$TOOLS_DIR/env.sh" "$TOOLS_DIR/bin/ghidra-headless"
    else
        log "check mode: no changes will be made"
    fi

    print_status

    if ((FAILURES > 0)); then
        if [[ "$MODE" == "check" ]]; then
            die "check failed: $FAILURES item(s) missing (nothing was installed)"
        fi
        die "$FAILURES item(s) still missing after installation"
    fi
    log "all good"
}

main "$@"
