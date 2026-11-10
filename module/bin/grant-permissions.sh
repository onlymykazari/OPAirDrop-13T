#!/system/bin/sh
set -eu
MODDIR=$(CDPATH= cd -- "${0%/*}/.." && pwd)
. "$MODDIR/bin/common.sh"
init_state
# A data-app Mosey install cannot hold every Oplus signature permission; grant
# what is available, record the rest and continue so the stack can still start.
failures=0
for permission in android.permission.NEARBY_WIFI_DEVICES android.permission.ACCESS_LOCAL_NETWORK android.permission.BLUETOOTH_SCAN android.permission.BLUETOOTH_ADVERTISE android.permission.ACCESS_FINE_LOCATION android.permission.ACCESS_COARSE_LOCATION android.permission.ACCESS_BACKGROUND_LOCATION android.permission.ACCESS_MEDIA_LOCATION; do
    if framework pm grant --user 0 "$PKG" "$permission" >> "$STATE/permission-grants.log" 2>&1; then :; else
        echo "Permission grant skipped: $permission"
        failures=$((failures+1))
    fi
done
[ "$failures" = 0 ] || echo "note: $failures permission grants unavailable to the data-app Mosey install"
