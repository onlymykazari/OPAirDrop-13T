#!/bin/sh
# Read the installed vendor UPKs through production asset code in app_process.
# No hooks, no LSPosed changes, no app install.
set -eu
root=$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)
sdk=${OSHARE_ANDROID_SDK:-$HOME/Library/Android/sdk}
work=$(mktemp -d)
remote=/data/local/tmp/oshare-template-test-$$.jar
trap 'rm -rf "$work"; adb shell rm -f "$remote" >/dev/null 2>&1 || true' EXIT
mkdir "$work/classes"
src="$root/app/src/main/java/com/tlsu/oshareairdrop"
javac -cp "$sdk/platforms/android-37.0/android.jar" -d "$work/classes" \
    "$root/tests/android/com/tlsu/oshareairdrop/Entry.java" \
    "$src/OShareSendingAssets.java" "$src/OShareSeedlingAssets.java" \
    "$root/tests/OShareTemplateProbe.java"
jar cf "$work/classes.jar" -C "$work/classes" .
"$sdk/build-tools/36.0.0/d8" --lib "$sdk/platforms/android-37.0/android.jar" \
    --output "$work/test.jar" "$work/classes.jar"
adb push "$work/test.jar" "$remote" >/dev/null
# Root can read another package's assets; createPackageContext needs the package
# to be visible to the caller, which the shell UID does not guarantee.
adb shell "su -c 'CLASSPATH=$remote app_process /system/bin com.tlsu.oshareairdrop.OShareTemplateProbe'"
