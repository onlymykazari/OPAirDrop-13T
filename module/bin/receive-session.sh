#!/system/bin/sh
# Root-owned background admission; independent of OShare's native visibility.
set -eu
MODDIR=$(CDPATH= cd -- "${0%/*}/.." && pwd)
. "$MODDIR/bin/common.sh"
. "$MODDIR/bin/coex-wifi.sh"
. "$MODDIR/bin/share-mode.sh"
[ "$(id -u)" = 0 ] || exit 2

receive_wanted() {
    [ "$(saved_share_mode)" = "$(active_share_mode)" ] || return 1
    [ "$(active_share_mode)" != quickshare ] || return 1
    # User-selected policy: the enabled module owns continuous reception.
    # OShare is the invitation UI host, not the switch or ten-minute timer.
    same_boot "$STATE/stack-boot" && [ ! -e "$STATE/disabled" ] &&
        [ ! -e "$MODDIR/disable" ] && [ ! -e "$MODDIR/remove" ] &&
        coex_available
}

# The built-in OShare only keeps com.oplus.oshare.OShareServer alive when its
# own receive switch passes the check performed inside the OShare process:
# oshare_state=1 additionally requires that process's cache to agree (not
# reachable from here), and 0/1 makes the service reset the setting and stop
# itself in onStartCommand. The stable on value is 2 (contacts visibility, no
# ten-minute timeout). The previous value is saved once and restored by
# `restore-state` when the module releases the stack.
oshare_state() {
    framework timeout 5 settings get system oshare_state 2>/dev/null || true
}
force_oshare_state() {
    oshare_previous=$(oshare_state)
    case "$oshare_previous" in
        2) return 0;;
    esac
    if [ ! -e "$STATE/oshare-state-before" ];then
        printf '%s\n' "${oshare_previous:-null}" > "$STATE/oshare-state-before" || return 1
    fi
    framework timeout 5 settings put system oshare_state 2 || return 1
    [ "$(oshare_state)" = 2 ] || return 1
    echo "OSHARE_RECEIVE_STATE_SET previous=${oshare_previous:-unknown} current=2"
}
restore_oshare_state() {
    if [ -e "$STATE/oshare-state-before" ];then
        oshare_previous=$(cat "$STATE/oshare-state-before" 2>/dev/null || true)
        case "$oshare_previous" in
            ''|null) ;;
            *)
                if framework timeout 5 settings put system oshare_state "$oshare_previous";then
                    echo "OSHARE_RECEIVE_STATE_RESTORED previous=$oshare_previous"
                else
                    echo "OSHARE_RECEIVE_STATE_RESTORE_FAILED previous=$oshare_previous" >&2
                fi
                ;;
        esac
    fi
    rm -f "$STATE/oshare-state-before" "$STATE/receive-host-degraded"
}
host_records() {
    framework timeout 8 dumpsys activity services "$1"
}
host_recorded() {
    # A ServiceRecord for the non-exported host is the reliable capability
    # signal: dumpsys package lists only intent-filtered components, so grep of
    # its output never proves that a service is missing.
    printf '%s\n' "$2" | grep -q 'com\.oplus\.oshare\.OShareServer'
}
start_oshare_host() {
    # Root may start the non-exported host. OShare then decides inside its own
    # process whether to survive; a returned start reply is not proof of life.
    oshare_degrade_reason=host-start-failed
    oshare_reply=$(framework timeout 8 am startservice --user 0 -n "$1/com.oplus.oshare.OShareServer") || true
    if [ -z "$oshare_reply" ];then
        echo "OSHARE_RECEIVE_HOST_START_FAILED pkg=$1"
        return 1
    fi
    if ! printf '%s\n' "$oshare_reply" | grep -q '^Starting service:';then
        oshare_degrade_reason=host-start-rejected
        echo "OSHARE_RECEIVE_HOST_START_REJECTED pkg=$1 reply=$oshare_reply"
        return 1
    fi
    # The service can stop itself within ~60 ms; the following Binder dump is
    # the liveness probe. Return 2 when the accepted start did not survive.
    oshare_records=$(host_records "$1") || return 1
    host_recorded "$1" "$oshare_records" && return 0
    oshare_degrade_reason=host-not-surviving
    echo "OSHARE_RECEIVE_HOST_STOPPED pkg=$1"
    return 2
}
ensure_host() {
    if start_oshare_host "$1";then return 0;else oshare_start_rc=$?;fi
    [ "$oshare_start_rc" = 2 ] || return 1
    # The host accepted the start and then killed itself: stabilize the switch
    # state and retry once before degrading.
    if ! force_oshare_state;then
        oshare_degrade_reason=oshare-state-unavailable
        echo "OSHARE_RECEIVE_STATE_UNAVAILABLE pkg=$1"
        return 1
    fi
    start_oshare_host "$1"
}

case "${1:-wanted}" in
    wanted)
        if receive_wanted; then echo 1; else echo 0; fi
        ;;
    ensure-ui)
        receive_wanted || exit 9
        if ! OSHARE=$(oshare_pkg);then
            echo 'OSHARE_RECEIVE_HOST_DEGRADED reason=oshare-not-installed'
            printf '%s\n' 'oshare-not-installed' > "$STATE/receive-host-degraded"
            exit 9
        fi
        records=$(host_records "$OSHARE") || exit 9
        # Start the non-exported host as root only when absent. No Activity is
        # opened and no native OShare visibility setting is written. A delegate
        # record alone is not a live receive host.
        if ! host_recorded "$OSHARE" "$records";then
            receive_wanted || exit 9
            if ! ensure_host "$OSHARE";then
                echo "OSHARE_RECEIVE_HOST_DEGRADED pkg=$OSHARE reason=${oshare_degrade_reason:-host-unavailable}"
                printf '%s\n' "${oshare_degrade_reason:-host-unavailable}" > "$STATE/receive-host-degraded"
                exit 9
            fi
            records=$(host_records "$OSHARE") || exit 9
            if ! host_recorded "$OSHARE" "$records";then
                echo "OSHARE_RECEIVE_HOST_DEGRADED pkg=$OSHARE reason=host-not-surviving"
                printf '%s\n' 'host-not-surviving' > "$STATE/receive-host-degraded"
                exit 9
            fi
        fi
        if ! printf '%s\n' "$records" | grep -q 'isFgsDelegate=true';then
            framework timeout 8 cmd activity set-foreground-service-delegate --user 0 "$OSHARE" start || exit 9
            # Own only the delegate started here; native foreground services
            # and any delegate already present are not ours to release.
            boot_id > "$STATE/receive-delegate-owned"
            records=$(host_records "$OSHARE") || exit 9
            printf '%s\n' "$records" | grep -q 'isFgsDelegate=true' || exit 9
        fi
        # Final liveness probe: the host checks its own switch asynchronously,
        # so only a record after the delegate commands proves it stayed up.
        records=$(host_records "$OSHARE") || exit 9
        if ! host_recorded "$OSHARE" "$records";then
            echo "OSHARE_RECEIVE_HOST_DEGRADED pkg=$OSHARE reason=host-not-surviving"
            printf '%s\n' 'host-not-surviving' > "$STATE/receive-host-degraded"
            exit 9
        fi
        rm -f "$STATE/receive-host-degraded"
        ;;
    ready)
        # Only advertise in an owned, current-boot coexistence session. Legacy
        # UI-only operation may restore/reconnect STA and is not background RX.
        if receive_wanted && same_boot "$STATE/ui-session" &&
           same_boot "$STATE/coex-session/boot" &&
           [ "$coex_wifi_network" = "$(cat "$STATE/coex-session/network" 2>/dev/null)" ]; then
            /system/bin/setprop debug.opairshare.receive.ready 1
            echo 1
        else
            /system/bin/setprop debug.opairshare.receive.ready 0
            echo 0
        fi
        ;;
    clear)
        /system/bin/setprop debug.opairshare.receive.ready 0
        ;;
    release-host)
        if same_boot "$STATE/receive-delegate-owned";then
            # Clearing admission is allowed during a transfer; removing its UI
            # host's foreground lifetime is allowed only after transfer cleanup.
            /system/bin/sh "$MODDIR/bin/transfer-idle.sh" || exit 9
            if OSHARE=$(oshare_pkg);then
                framework timeout 8 cmd activity set-foreground-service-delegate --user 0 "$OSHARE" stop || exit 9
            fi
            rm -f "$STATE/receive-delegate-owned"
        fi
        ;;
    restore-state)
        # Explicit module stop only: hand the OShare receive switch back to the
        # value that was present before the module changed it.
        restore_oshare_state
        ;;
    *) echo 'Usage: receive-session.sh wanted|ensure-ui|ready|clear|release-host|restore-state' >&2; exit 2;;
esac
