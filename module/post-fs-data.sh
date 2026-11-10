#!/system/bin/sh
MODDIR=${0%/*}
STATE=/data/adb/opairshare
mkdir -p "$STATE"
chmod 0700 "$STATE"
/system/bin/sh "$MODDIR/bin/gms-unlock.sh" "$MODDIR" > "$STATE/gms-unlock.log" 2>&1
# Regional OxygenOS images keep the Mosey priv-app out of the boot package scan.
# Override that decision before PackageManager scans the system partitions.
/system/bin/sh "$MODDIR/bin/appv2-override.sh" "$MODDIR" > "$STATE/appv2-mount.log" 2>&1 || true
