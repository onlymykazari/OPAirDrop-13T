#!/system/bin/sh
MODDIR=${0%/*}
. "$MODDIR/bin/root-runtime.sh"
root_enter_global "$0" "$@" || exit 2
. "$MODDIR/bin/common.sh"
init_state
rm -f "$STATE/coex-off" "$STATE/coex-same149-only"
: > "$STATE/startup-trace.log"
startup_trace BOOT_SERVICE_ENTER
i=0
while [ "$(getprop sys.boot_completed)" != 1 ] && [ "$i" -lt 90 ];do sleep 2;i=$((i+1));done
[ "$(getprop sys.boot_completed)" = 1 ] || exit 2
startup_trace ANDROID_READY
. "$MODDIR/bin/share-mode.sh"
init_share_mode || exit 3
# Complete a recovery-mode install or an LSPosed configuration deferred at install.
if [ -f "$STATE/oshare-setup-pending" ]; then
    /system/bin/sh "$MODDIR/bin/install-oshare.sh" "$MODDIR" boot >> "$STATE/oshare-install.log" 2>&1 || true
fi
# Installer enables one boot attempt. A failed boot never reloads in a loop.
# A failure marker is tagged with its boot id: it only suppresses the boot that
# produced it. An explicit user stop leaves an empty marker and stays honoured.
if [ -e "$STATE/disabled" ]; then
    case "$(cat "$STATE/disabled" 2>/dev/null)" in
        ''|"$(boot_id)") exit 0;;
    esac
    rm -f "$STATE/disabled" || exit 3
fi
# Per-boot progress marker: a new boot always starts from a fresh stack.
rm -f "$STATE/startup-incomplete"
[ -e "$STATE/autostart" ] || exit 0
if [ -e "$STATE/startup-incomplete" ];then
    touch "$STATE/disabled"
    echo 'Prior startup did not finish; manual inspection required' > "$STATE/boot-start.log"
    exit 3
fi
# A cold boot before the first unlock cannot start the Mosey data app, so the
# provider/authentication stage fails transiently. Retry a bounded number of
# times (each attempt rolls the stack back first) while waiting for unlock.
startup_trace BOOT_START_BEGIN
if boot_start_with_retries 3;then
    log -t opairshare-quickshare 'r24 resident driver, transfer callbacks and UI lifecycle ready'
else
    log -t opairshare-quickshare 'r24 startup failed; no automatic retry'
fi
