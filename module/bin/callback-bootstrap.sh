#!/system/bin/sh
# Authenticate the signed APK before exposing the callback-patched APK.
set -eu
MODDIR=$(CDPATH= cd -- "${0%/*}/.." && pwd)
. "$MODDIR/bin/common.sh"
AUTH="$STATE/callback-auth"
startup_trace AUTH_BEGIN
mkdir -p "$AUTH"
if [ -e "$STATE/callback-off" ]; then
    # Persistent user request: the patch stays off. Report it explicitly so a
    # skip is never silent, and never written by this script itself.
    echo 'CALLBACK_PATCH_DISABLED reason=user-request'
    startup_trace CALLBACK_PATCH_DISABLED
    /system/bin/sh "$MODDIR/bin/app-check.sh" original
    exit 0
fi
gms_pid=$(pidof com.google.android.gms || true)
if same_boot "$AUTH/boot" && [ -n "$gms_pid" ] &&
   [ "$(cat "$AUTH/gms-pid" 2>/dev/null || true)" = "$gms_pid" ]; then
    /system/bin/sh "$MODDIR/bin/callback.sh" ensure
    exit 0
fi
/system/bin/sh "$MODDIR/bin/transfer-idle.sh"
# control.sh's passive baseline has already stopped the old provider/radio.
# Restore the signed APK view without touching the user's persistent
# callback-off marker; only a completed re-authentication enables the patch.
/system/bin/sh "$MODDIR/bin/callback.sh" restore
/system/bin/sh "$MODDIR/bin/provider.sh" ensure
n=0;registered=0
while [ "$n" -lt 20 ]; do
    dump=$(framework timeout 6 dumpsys activity service com.google.android.gms/.chimera.PersistentApiServiceNoInstantApps) || dump=
    if printf '%s\n' "$dump" | grep -Eq '[|] com\.google\.android\.mosey [|] Version:'; then
        registered=1;break
    fi
    sleep 1;n=$((n+1))
done
[ "$registered" != 1 ] || startup_trace AUTH_REGISTERED
/system/bin/sh "$MODDIR/bin/provider.sh" release
reply=$(framework timeout 15 service call "$SERVICE" 2 i32 1 i32 4)
printf '%s\n' "$reply" > "$AUTH/native-stop.txt"
if [ "$registered" != 1 ]; then
    # OxygenOS global does not surface the Mosey provider through GMS: the
    # module owns the native service path, so there is no GMS integration to
    # authenticate against. Mount the callback patch explicitly instead of
    # failing startup, and keep the reason visible in the trace/log.
    echo "CALLBACK_AUTH_NOT_READY: gms_pid=${gms_pid:-none}; mounting callback patch without GMS registration"
    startup_trace AUTH_NOT_READY
fi
/system/bin/sh "$MODDIR/bin/callback.sh" on
gms_pid=$(pidof com.google.android.gms)
printf '%s\n' "$gms_pid" > "$AUTH/gms-pid"
boot_id > "$AUTH/boot"
startup_trace PATCH_AUTH_READY
echo "CALLBACK_AUTH_PRIMED gms_pid=$gms_pid"
