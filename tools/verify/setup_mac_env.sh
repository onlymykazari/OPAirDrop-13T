#!/usr/bin/env bash
# Set up the optional OpenDrop-based Mac->phone sender used by the harness.
#
# The core verification path (AWDL scan + phone evidence + verdict) has no
# third-party dependencies.  Only the experimental Mac->phone send needs
# OpenDrop, which is installed here into an isolated virtualenv under
# tools/verify/.venv (git-ignored, never committed).
#
# Usage:
#   tools/verify/setup_mac_env.sh
#   tools/verify/setup_mac_env.sh --check     # verify only, do not install
#
# Requirements on macOS: python3, openssl (system), libarchive via Homebrew
# (OpenDrop needs a newer libarchive than macOS ships).

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
VENV="${VENV:-$HERE/.venv}"
PIP_CACHE="${PIP_CACHE_DIR:-$HERE/.pip-cache}"
CHECK_ONLY=0

for arg in "$@"; do
    case "$arg" in
        --check) CHECK_ONLY=1 ;;
        -h|--help) sed -n '2,16p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "unknown argument: $arg" >&2; exit 64 ;;
    esac
done

failures=0
check() {
    label="$1"; shift
    if "$@" >/dev/null 2>&1; then
        printf 'ok   %s\n' "$label"
    else
        printf 'FAIL %s\n' "$label"
        failures=$((failures + 1))
    fi
}

printf '== base requirements ==\n'
if command -v python3 >/dev/null 2>&1; then
    printf 'ok   python3 %s\n' "$(python3 -c 'import platform; print(platform.python_version())')"
else
    printf 'FAIL python3\n'; failures=$((failures + 1))
fi
check "openssl" bash -c 'command -v openssl'
check "libarchive (Homebrew)" bash -c 'test -e /opt/homebrew/opt/libarchive/lib/libarchive.dylib || test -e /usr/local/opt/libarchive/lib/libarchive.dylib'
check "awdl0 exists" bash -c 'ifconfig awdl0 >/dev/null'

if [ "$CHECK_ONLY" = 0 ]; then
    printf '\n== creating OpenDrop virtualenv at %s ==\n' "$VENV"
    if [ ! -x "$VENV/bin/python" ]; then
        python3 -m venv "$VENV" || { echo "venv creation failed" >&2; exit 1; }
    fi
    export PIP_CACHE_DIR="$PIP_CACHE"
    "$VENV/bin/pip" install --quiet --disable-pip-version-check \
        "opendrop==0.13.0" "setuptools<81" || { echo "pip install failed" >&2; exit 1; }
fi

printf '\n== OpenDrop runtime check ==\n'
if [ -x "$VENV/bin/python" ]; then
    if ( cd "$HERE" && HOME="$HERE/.opendrop-home" "$VENV/bin/python" -c \
            'import opendrop, opendrop.cli; print("opendrop", opendrop.__version__)' 2>/dev/null ); then
        printf 'ok   opendrop import\n'
    else
        printf 'FAIL opendrop import\n'
        failures=$((failures + 1))
    fi
else
    printf 'FAIL opendrop venv missing (run without --check to install)\n'
    failures=$((failures + 1))
fi

printf '\n'
if [ "$failures" -gt 0 ]; then
    printf '%d check(s) failed.\n' "$failures" >&2
    if ! test -e /opt/homebrew/opt/libarchive/lib/libarchive.dylib; then
        printf 'hint: brew install libarchive\n' >&2
    fi
    exit 1
fi
printf 'Mac sender environment is ready: %s/bin/opendrop\n' "$VENV"
