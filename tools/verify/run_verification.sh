#!/usr/bin/env bash
# One-click Mac-side AWDL AirDrop verification run for the OnePlus 13T port.
#
# It performs, in order:
#   1. an AWDL DNS-SD self-test + AirDrop peer scan on awdl0 (airdrop_scan.py),
#   2. a read-only phone evidence snapshot over adb (collect_phone_evidence.py),
#   3. a conservative pass/fail/undetermined verdict (judge.py),
#   4. optionally, an OpenDrop Mac->phone send attempt (airdrop_send.py).
#
# Everything is written under <out>/ so a run is reproducible and reviewable:
#   <out>/transcript.log    stdout/stderr of the run
#   <out>/scan.json         structured scan result
#   <out>/phone/phone.json  structured phone evidence + raw artifacts
#   <out>/verdict.json      verdict with per-check details and missing conditions
#   <out>/verdict.md        short human-readable summary
#   <out>/send.json         OpenDrop send attempt (only with --send)
#
# Exit codes mirror the verdict: 0 pass, 1 fail, 2 undetermined, 3 harness error.
#
# Examples:
#   tools/verify/run_verification.sh
#   tools/verify/run_verification.sh --duration 20 --out /tmp/run1
#   tools/verify/run_verification.sh --preflight-only
#   tools/verify/run_verification.sh --skip-phone
#   tools/verify/run_verification.sh --send /tmp/hello.txt --expect CPH2723

set -u

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
PYTHON="${PYTHON:-python3}"
DURATION=15
OUT=""
SKIP_PHONE=0
PREFLIGHT_ONLY=0
SEND_FILE=""
SERIAL=()
EXPECT=()

usage() {
    sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
    exit 0
}

while [ $# -gt 0 ]; do
    case "$1" in
        --duration) DURATION="${2:-15}"; shift 2 ;;
        --out) OUT="${2:-}"; shift 2 ;;
        --skip-phone) SKIP_PHONE=1; shift ;;
        --preflight-only) PREFLIGHT_ONLY=1; shift ;;
        --send) SEND_FILE="${2:-}"; shift 2 ;;
        --serial) SERIAL=(--serial "${2:-}"); shift 2 ;;
        --expect) EXPECT+=(--expect "${2:-}"); shift 2 ;;
        -h|--help) usage ;;
        *) echo "unknown argument: $1" >&2; exit 64 ;;
    esac
done

if ! command -v "$PYTHON" >/dev/null 2>&1; then
    echo "python3 not found" >&2
    exit 3
fi
if [ "$(uname -s)" != "Darwin" ]; then
    echo "this harness requires macOS (AWDL/AirDrop host side)" >&2
    exit 3
fi

STAMP="$(date +%Y%m%dT%H%M%S%z)"
if [ -z "$OUT" ]; then
    OUT="$HERE/runs/$STAMP"
fi
mkdir -p "$OUT" || { echo "cannot create output dir $OUT" >&2; exit 3; }
OUT="$(cd "$OUT" && pwd)"
TRANSCRIPT="$OUT/transcript.log"

say() { printf '%s\n' "$*" | tee -a "$TRANSCRIPT"; }
step() { say ""; say "=== $* ==="; }

SCAN_JSON="$OUT/scan.json"
PHONE_DIR="$OUT/phone"
PHONE_JSON="$PHONE_DIR/phone.json"
VERDICT_JSON="$OUT/verdict.json"
VERDICT_MD="$OUT/verdict.md"
SEND_JSON="$OUT/send.json"

say "OPAirDrop AirDrop verification — $(date '+%Y-%m-%d %H:%M:%S %z')"
say "host: $(uname -sm)  run dir: $OUT"

COUNTERS_BEFORE="$OUT/phone/counters-before.json"
COUNTERS_AFTER="$OUT/phone/counters-after.json"

# --- optional phone counter snapshot before the scan ------------------------
if [ "$SKIP_PHONE" = 0 ]; then
    mkdir -p "$OUT/phone"
    "$PYTHON" "$HERE/collect_phone_evidence.py" --counters-only "$COUNTERS_BEFORE" \
        "${SERIAL[@]+"${SERIAL[@]}"}" >/dev/null 2>&1 || true
    if [ -s "$COUNTERS_BEFORE" ]; then
        say "phone counters before scan: $(cat "$COUNTERS_BEFORE")"
    fi
fi

# --- step 1: host preflight --------------------------------------------------
step "1/3 AWDL host preflight + AirDrop scan (${DURATION}s)"
if [ "$PREFLIGHT_ONLY" = 1 ]; then
    "$PYTHON" "$HERE/airdrop_scan.py" --selftest-only --json "$SCAN_JSON" 2>&1 | tee -a "$TRANSCRIPT"
    preflight_rc=${PIPESTATUS[0]}
    say "preflight exit=$preflight_rc"
    exit "$preflight_rc"
fi

"$PYTHON" "$HERE/airdrop_scan.py" --duration "$DURATION" --json "$SCAN_JSON" 2>&1 | tee -a "$TRANSCRIPT"
scan_rc=${PIPESTATUS[0]}
say "scan exit=$scan_rc (0 peers found, 3 none, 4 host problem, 5 self-test failed)"
if [ "$scan_rc" = 4 ] || [ "$scan_rc" = 5 ]; then
    say "AWDL host path unusable; recording verdict as harness error"
fi

# --- optional phone counter snapshot after the scan -------------------------
if [ "$SKIP_PHONE" = 0 ] && [ -s "$COUNTERS_BEFORE" ]; then
    "$PYTHON" "$HERE/collect_phone_evidence.py" --counters-only "$COUNTERS_AFTER" \
        "${SERIAL[@]+"${SERIAL[@]}"}" >/dev/null 2>&1 || true
    if [ -s "$COUNTERS_AFTER" ]; then
        say "phone counters after scan: $(cat "$COUNTERS_AFTER")"
    fi
fi

# --- step 2: phone evidence --------------------------------------------------
if [ "$SKIP_PHONE" = 1 ]; then
    step "2/3 phone evidence: skipped (--skip-phone)"
else
    step "2/3 phone evidence snapshot (read-only adb)"
    "$PYTHON" "$HERE/collect_phone_evidence.py" --out "$PHONE_DIR" \
        --tar "$OUT/phone-evidence.tar.gz" "${SERIAL[@]+"${SERIAL[@]}"}" 2>&1 \
        | tee -a "$TRANSCRIPT"
    phone_rc=${PIPESTATUS[0]}
    say "phone evidence exit=$phone_rc"
    if [ "$phone_rc" != 0 ]; then
        say "phone evidence incomplete; judges will mark discovery undetermined"
    fi
fi

# --- step 3: judge -----------------------------------------------------------
step "3/3 verdict"
judge_args=(--scan "$SCAN_JSON" --out "$VERDICT_JSON" --markdown "$VERDICT_MD" --label "$STAMP")
if [ ! -s "$PHONE_JSON" ]; then
    say "no phone evidence at $PHONE_JSON; judging host/scan only"
else
    judge_args+=(--phone "$PHONE_JSON")
fi
if [ -s "$COUNTERS_BEFORE" ] && [ -s "$COUNTERS_AFTER" ]; then
    judge_args+=(--counters-before "$COUNTERS_BEFORE" --counters-after "$COUNTERS_AFTER")
fi
if [ "${#EXPECT[@]}" -gt 0 ]; then
    judge_args+=("${EXPECT[@]}")
fi

"$PYTHON" "$HERE/judge.py" "${judge_args[@]}" > "$OUT/verdict.stdout.json" 2> "$OUT/verdict.stderr.log"
judge_rc=$?
cat "$OUT/verdict.stdout.json" | tee -a "$TRANSCRIPT" >/dev/null
if [ -s "$OUT/verdict.stderr.log" ]; then
    cat "$OUT/verdict.stderr.log" | tee -a "$TRANSCRIPT" >/dev/null
fi
say "verdict exit=$judge_rc"

# --- optional step 4: Mac -> phone send --------------------------------------
if [ -n "$SEND_FILE" ]; then
    step "4/4 Mac -> phone send via OpenDrop (experimental)"
    "$PYTHON" "$HERE/airdrop_send.py" --scan "$SCAN_JSON" --file "$SEND_FILE" \
        --out "$SEND_JSON" 2>&1 | tee -a "$TRANSCRIPT"
    send_rc=${PIPESTATUS[0]}
    say "send exit=$send_rc"
    judge_args+=(--send-result "$SEND_JSON")
    "$PYTHON" "$HERE/judge.py" "${judge_args[@]}" > "$OUT/verdict.stdout.json" 2> "$OUT/verdict.stderr.log"
    judge_rc=$?
    cat "$OUT/verdict.stdout.json" | tee -a "$TRANSCRIPT" >/dev/null
    say "verdict exit=$judge_rc (with send result)"
fi

# --- summary -----------------------------------------------------------------
if [ -s "$VERDICT_MD" ]; then
    step "summary"
    cat "$VERDICT_MD" | tee -a "$TRANSCRIPT"
fi

say ""
say "artifacts:"
say "  scan        $SCAN_JSON"
if [ -s "$PHONE_JSON" ]; then
    say "  phone       $PHONE_JSON"
    say "  phone raw   $PHONE_DIR/raw/"
fi
say "  verdict     $VERDICT_JSON"
say "  markdown    $VERDICT_MD"
say "  transcript  $TRANSCRIPT"
if [ -n "$SEND_FILE" ]; then
    say "  send        $SEND_JSON"
fi
exit "$judge_rc"
