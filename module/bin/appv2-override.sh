#!/system/bin/sh
# Hide the OEM app_v2.xml rule that keeps the Mosey priv-app out of the boot
# package scan on regional OxygenOS images, then add an additive /my_manifest
# enable entry for the same package (the mechanism the image already uses for
# other packages). Runs from post-fs-data so the overrides are visible before
# PackageManager scans the system partitions.
#
# On ColorOS images the configuration has no Mosey rule and this is a no-op.
set -eu
MODDIR=${1:-${0%/*}/..}
STATE=/data/adb/opairshare
PKG=com.google.android.mosey
mkdir -p "$STATE"
chmod 0700 "$STATE"
init_mount() {
    if [ -x /data/adb/ksu/bin/busybox ]; then
        /data/adb/ksu/bin/busybox mount "$@" 2>/dev/null
    else
        mount "$@" 2>/dev/null
    fi
}
prepare() {
    chown 0:0 "$1" 2>/dev/null || true
    chmod 0644 "$1" 2>/dev/null || true
    chcon u:object_r:system_file:s0 "$1" 2>/dev/null || true
}
overrides=0

# 1. Additive enable entry. The image already resolves other packages this way,
# so this keeps the OEM disable rule intact and lets the enable priority win.
MANIFEST="$STATE/appv2-manifest.xml"
generate_manifest() {
    # Derive the override from the visible /my_manifest config so unrelated
    # OEM entries are preserved. Insert before the closing root tag.
    for source in /my_manifest/etc/config/app_v2.xml /mnt/vendor/my_manifest/etc/config/app_v2.xml; do
        [ -f "$source" ] || continue
        if grep -q "pkg=\"$PKG\"" "$source" 2>/dev/null; then return 1; fi
        tmp="$STATE/appv2-manifest.xml.tmp"
        sed "s#</app>#<enable pkg=\"$PKG\" priority=\"6\"/></app>#" "$source" > "$tmp" 2>/dev/null || continue
        grep -q "pkg=\"$PKG\"" "$tmp" 2>/dev/null || { rm -f "$tmp"; continue; }
        chmod 0644 "$tmp" 2>/dev/null || true
        mv "$tmp" "$MANIFEST" 2>/dev/null || true
        return 0
    done
    return 1
}
if [ ! -s "$MANIFEST" ]; then generate_manifest || true; fi
if [ -s "$MANIFEST" ]; then
    prepare "$MANIFEST"
    for target in /my_manifest/etc/config/app_v2.xml /mnt/vendor/my_manifest/etc/config/app_v2.xml; do
        [ -f "$target" ] || continue
        if init_mount -o bind "$MANIFEST" "$target"; then
            init_mount -o remount,bind,ro "$target" 2>/dev/null || true
            echo "manifest enable override -> $target"
            overrides=$((overrides+1))
        fi
    done
fi

# 2. Hide the disable rule on every visible path alias of the stock config.
FILTER="$STATE/appv2-mosey.xml"
for target in /my_stock/etc/config/app_v2.xml /mnt/vendor/my_stock/etc/config/app_v2.xml; do
    [ -f "$target" ] || continue
    if ! grep -q "$PKG" "$target" 2>/dev/null; then
        echo "clean: $target"
        continue
    fi
    grep -v "$PKG" "$target" > "$FILTER" 2>/dev/null || true
    [ -s "$FILTER" ] || continue
    prepare "$FILTER"
    if init_mount -o bind "$FILTER" "$target"; then
        init_mount -o remount,bind,ro "$target" 2>/dev/null || true
        echo "stock disable filtered -> $target"
        overrides=$((overrides+1))
    fi
done
echo "appv2 overrides applied=$overrides"
