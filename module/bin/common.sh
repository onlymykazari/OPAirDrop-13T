#!/system/bin/sh
STATE=/data/adb/opairshare
PKG=com.google.android.mosey
COMP=$PKG/.ExternalSharingService
SERVICE=com.google.android.moseyservice.IMoseyService/default
# OShare is com.coloros.oshare on ColorOS and com.oneplus.oshare on OxygenOS;
# both built-in builds declare the com.oplus.oshare.* components. Resolve the
# installed package instead of assuming one regional name.
OSHARE_PKGS='com.coloros.oshare com.oneplus.oshare'
oshare_installed() {
    framework timeout 4 pm path --user 0 "$1" 2>/dev/null | grep -q '^package:'
}
oshare_pkg() {
    for oshare_candidate in $OSHARE_PKGS; do
        if oshare_installed "$oshare_candidate"; then
            printf '%s\n' "$oshare_candidate"
            return 0
        fi
    done
    return 1
}
# The global OxygenOS image ships the Mosey priv-app as MoseyApp/MoseyApp.apk,
# while the module payload and the ColorOS image use base.apk. PackageManager's
# cached system scan list expects the OEM file name, so a module that only
# provides base.apk is skipped entirely. Accept both names and prefer the OEM
# one that is actually mounted.
mosey_system_apk_name() {
    mosey_dir=${1:-/system_ext/priv-app/MoseyApp}
    for mosey_name in MoseyApp.apk base.apk; do
        if [ -f "$mosey_dir/$mosey_name" ]; then
            printf '%s\n' "$mosey_name"
            return 0
        fi
    done
    return 1
}
mosey_system_apk() {
    mosey_dir=${1:-/system_ext/priv-app/MoseyApp}
    mosey_name=$(mosey_system_apk_name "$mosey_dir") || return 1
    printf '%s\n' "$mosey_dir/$mosey_name"
}
boot_id() { cat /proc/sys/kernel/random/boot_id; }
loaded() { grep -q "^$1 " /proc/modules; }
same_boot() { [ -r "$1" ] && [ "$(cat "$1")" = "$(boot_id)" ]; }
module_note() { od -An -tx1 "/sys/module/$1/notes/.note.gnu.build-id" 2>/dev/null | tr -d ' \n'; }
pid_live() {
    case "$1" in ''|*[!0-9]*) return 1;; esac
    [ -r "/proc/$1/stat" ] || return 1
    read -r ps_pid ps_name ps_state ps_rest < "/proc/$1/stat" || return 1
    case "$ps_state" in Z|X) return 1;; esac
}
pid_is() {
    pid_live "$1" || return 1
    timeout 2 grep -aFq -- "$2" "/proc/$1/cmdline" 2>/dev/null
}
init_state() { mkdir -p "$STATE"; chmod 700 "$STATE"; }
startup_trace() {
    # Same monotonic time base as Android elapsedRealtime, independent of the
    # wall clock being corrected during boot. Milestones contain no user data.
    trace_ms=$(awk '{printf "%.0f",$1*1000}' /proc/uptime) || return 0
    printf 'STARTUP stage=%s elapsed_ms=%s\n' "$1" "$trace_ms" >> "$STATE/startup-trace.log" || true
}
framework() {
    # KernelSU standalone ash prefers BusyBox applets even with Android PATH.
    # Pin framework tools; Binder commands still receive pipe FDs via capture.
    fw_tool=$1; shift
    case "$fw_tool" in
        timeout)
            fw_seconds=$1; shift
            fw_child=$1; shift
            case "$fw_child" in
                am|cmd|dumpsys|pm|service|svc|settings) ;;
                *) echo "Unsupported timed framework tool: $fw_child" >&2; return 2;;
            esac
            set -- /system/bin/timeout "$fw_seconds" "/system/bin/$fw_child" "$@"
            ;;
        am|cmd|dumpsys|pm|service|svc|settings) set -- "/system/bin/$fw_tool" "$@";;
        /*) set -- "$fw_tool" "$@";;
        *) echo "Unsupported framework tool: $fw_tool" >&2; return 2;;
    esac
    if fw_output=$("$@" 2>&1); then fw_rc=0; else fw_rc=$?; fi
    printf '%s\n' "$fw_output"
    return "$fw_rc"
}
wifi_restore() {
    case "$1" in 1) wifi_action=enable;; 0) wifi_action=disable;; *) return 3;; esac
    echo "WIFI_RESTORE_REQUEST desired=$1"
    startup_trace WIFI_RESTORE_REQUEST
    framework timeout 5 svc wifi "$wifi_action" || return 3
    wifi_wait "$1" || return 3
    echo "WIFI_RESTORE_CONFIRMED desired=$1"
    startup_trace WIFI_RESTORE_CONFIRMED
}
wifi_state() {
    wifi_text=$(framework timeout 5 cmd wifi status) || return 3
    case "$wifi_text" in
        'Wifi is enabled'*) echo 1;;
        'Wifi is disabled'*) echo 0;;
        *) echo 'Cannot determine runtime Wi-Fi state' >&2; return 3;;
    esac
}
wifi_wait() {
    case "$1" in 0|1) ;; *) return 3;; esac
    wifi_attempt=0
    while [ "$wifi_attempt" -lt 20 ];do
        wifi_actual=$(wifi_state) || wifi_actual=unknown
        [ "$wifi_actual" != "$1" ] || return 0
        sleep 1;wifi_attempt=$((wifi_attempt+1))
    done
    echo "WIFI_STATE_TIMEOUT desired=$1 actual=$wifi_actual" >&2
    return 3
}
wifi_startup_state() {
    # At boot the framework can still report disabled while bringing up a
    # user-enabled radio. Preserve the saved toggle before our temporary stop.
    wifi_runtime=$(wifi_state) || return 3
    wifi_saved=$(/system/bin/timeout 4 /system/bin/settings get global wifi_on 2>/dev/null) || wifi_saved=unknown
    case "$wifi_saved" in
        1|2) wifi_desired=1;;
        0|3) wifi_desired=0;;
        *) wifi_desired=$wifi_runtime;;
    esac
    echo "WIFI_STARTUP_SNAPSHOT runtime=$wifi_runtime persisted=$wifi_saved desired=$wifi_desired" >&2
    echo "$wifi_desired"
}
sysext_path() {
    if [ -f "$MODDIR/system/system_ext/$1" ]; then echo "$MODDIR/system/system_ext/$1";
    else echo "$MODDIR/system_ext/$1"; fi
}
active_services() {
    framework timeout 8 dumpsys activity services "$PKG" |
        sed -n '/  User 0 active services:/,$p'
}
kernel_matches() {
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_native_data_rx)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_awdl_raw_rx)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_awdl_backpressure)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_awdl_target_auto)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_awdl_rx_auto)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_awdl_rx_rearm)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_sta_coexist)" = 3 ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_sta_regular_rx)" = Y ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_sta_action_rx)" = Y ] &&
    [ "$(module_note qca_cld3_peach_v2)" = "$NOTE_qca_cld3_peach_v2" ] &&
    [ "$(module_note mac80211)" = "$NOTE_mac80211" ] &&
    [ "$(module_note wonder)" = "$NOTE_wonder" ] &&
    [ "$(module_note opairshare_wonder_provider)" = "$NOTE_opairshare_wonder_provider" ] &&
    [ "$(cat /sys/module/qca_cld3_peach_v2/parameters/passthru_awdl_wmi_raw)" = Y ]
}
turbo_module_args() {
    # Persistent choice made with bin/turbo.sh; default is ON.
    [ -e "$STATE/turbo-off" ] && return 0
    if [ -e "$STATE/turbo-fast" ]; then
        echo "passthru_awdl_amsdu=2 passthru_awdl_amsdu_max=5 passthru_awdl_amsdu_bytes=7935 passthru_awdl_phy=3 passthru_awdl_mcs=8 passthru_awdl_nss=2 passthru_awdl_collect_us=1000"
        return 0
    fi
    if [ -e "$STATE/turbo-vht" ]; then phy=3; mcs=8; else phy=2; mcs=7; fi
    echo "passthru_awdl_amsdu=2 passthru_awdl_amsdu_max=4 passthru_awdl_amsdu_bytes=6000 passthru_awdl_phy=$phy passthru_awdl_mcs=$mcs"
}

boot_log() {
    printf '%s\n' "$*" >> "$STATE/boot-start.log" 2>/dev/null || true
    if command -v log >/dev/null 2>&1; then
        log -t opairshare-quickshare "r24 $*" >/dev/null 2>&1 || true
    fi
}
boot_retryable_rc() {
    # control.sh start rolls the whole stack back before it returns a failure.
    # Only states that can settle later during boot are retried: Wi-Fi HAL or
    # resume (4), native Binder (5), provider/authentication (6), radio cleanup
    # (7) and session/Wi-Fi restore (8). Admission and ABI errors never retry.
    case "$1" in
        4|5|6|7|8) return 0;;
    esac
    return 1
}
boot_rollback_complete() {
    # A failed start must have restored the stock stack before another attempt;
    # stale ownership markers mean the rollback did not complete.
    for boot_marker in stack-boot qca-swapped mac-swapped provider-added restoring hal-paused; do
        [ ! -e "$STATE/$boot_marker" ] || return 1
    done
}
boot_unlocked() {
    [ "$(getprop sys.user.0.ce_available 2>/dev/null)" = true ] && return 0
    framework timeout 5 dumpsys user 2>/dev/null | grep -q 'State: RUNNING_UNLOCKED'
}
boot_wait_unlock() {
    # Before the first unlock Mosey's credential-encrypted storage is not
    # available, so the provider/authentication stage fails by design. Wait for
    # the user (bounded to five minutes) instead of repeating full driver swaps.
    boot_wait=0
    while [ "$boot_wait" -lt 60 ]; do
        [ -e "$STATE/boot-retry-active" ] && [ -e "$STATE/autostart" ] &&
            [ ! -e "$MODDIR/disable" ] && [ ! -e "$MODDIR/remove" ] || return 1
        boot_unlocked && return 0
        sleep 5
        boot_wait=$((boot_wait+1))
    done
    echo 'BOOT_UNLOCK_WAIT_TIMEOUT: continuing with a bounded retry' >&2
    return 0
}
boot_start_with_retries() {
    boot_max_attempts=${1:-3}
    boot_attempt=0
    boot_rc=1
    : > "$STATE/boot-start.log"
    while [ "$boot_attempt" -lt "$boot_max_attempts" ]; do
        boot_attempt=$((boot_attempt+1))
        startup_trace BOOT_START_ATTEMPT
        printf '\n=== boot start attempt %s of %s ===\n' "$boot_attempt" "$boot_max_attempts" >> "$STATE/boot-start.log"
        if /system/bin/sh "$MODDIR/bin/control.sh" start >> "$STATE/boot-start.log" 2>&1; then
            boot_rc=0
        else
            boot_rc=$?
        fi
        if [ "$boot_rc" = 0 ]; then
            startup_trace BOOT_START_READY
            rm -f "$STATE/boot-retry-active"
            return 0
        fi
        boot_log "boot start attempt $boot_attempt failed rc=$boot_rc"
        startup_trace BOOT_START_FAILED
        if ! boot_retryable_rc "$boot_rc"; then
            boot_log 'boot start failed with a non-transient error; no retry'
            break
        fi
        if ! boot_rollback_complete; then
            boot_log 'stack rollback incomplete; no retry'
            break
        fi
        if [ "$boot_attempt" -ge "$boot_max_attempts" ]; then break; fi
        # These markers belong to the attempt that just rolled back and are
        # cleared only here, never by an unrelated failure path.
        rm -f "$STATE/disabled" "$STATE/startup-incomplete"
        touch "$STATE/boot-retry-active" || break
        if ! boot_wait_unlock; then
            boot_log 'boot retry cancelled by an explicit stop'
            break
        fi
        boot_delay=$((boot_attempt*15))
        boot_log "retrying boot start in ${boot_delay}s"
        startup_trace BOOT_START_RETRY_WAIT
        sleep "$boot_delay"
    done
    rm -f "$STATE/boot-retry-active"
    # Tag the failure with the boot it happened in. An explicit user stop
    # leaves an empty marker, which stays persistent across reboots.
    boot_id > "$STATE/disabled"
    return "$boot_rc"
}
