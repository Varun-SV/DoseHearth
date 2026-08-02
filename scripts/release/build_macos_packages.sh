#!/bin/bash
set -euo pipefail

usage() {
  printf 'Usage: %s VERSION ARCH BUILD_NUMBER RUNTIME_DIR OUTPUT_DIR\n' "$0" >&2
  exit 2
}

[ "$#" -eq 5 ] || usage
version=$1
architecture=$2
build_number=$3
apple_version=${version%%-*}
package_version="$apple_version.$build_number"
runtime_dir=$(cd "$4" && pwd)
output_dir=$5
repo_root=$(cd "$(dirname "$0")/../.." && pwd)

case "$architecture" in
  x64|arm64) ;;
  *) usage ;;
esac

mkdir -p "$output_dir"
output_dir=$(cd "$output_dir" && pwd)
stage="$output_dir/macos-stage"
pkgroot="$stage/root"
resources="$stage/resources"
rm -rf "$stage"
mkdir -p \
  "$pkgroot/Library/Application Support/DoseHearth/runtime" \
  "$pkgroot/Library/Application Support/DoseHearth/data/logs" \
  "$pkgroot/Library/LaunchDaemons" \
  "$pkgroot/Library/LaunchAgents" \
  "$pkgroot/usr/local/bin" \
  "$pkgroot/Applications/DoseHearth Server.app/Contents/MacOS" \
  "$pkgroot/Applications/DoseHearth Server.app/Contents/Resources" \
  "$resources"

cp "$runtime_dir/dosehearth-server" \
  "$pkgroot/Library/Application Support/DoseHearth/runtime/dosehearth-server"
cp "$runtime_dir/dosehearth-tray" \
  "$pkgroot/Applications/DoseHearth Server.app/Contents/MacOS/dosehearth-tray"
cp "$repo_root/packaging/native/dosehearth" "$pkgroot/usr/local/bin/dosehearth"
cp "$repo_root/packaging/macos/in.varunsv.dosehearth.server.plist" \
  "$pkgroot/Library/LaunchDaemons/in.varunsv.dosehearth.server.plist"
cp "$repo_root/packaging/macos/in.varunsv.dosehearth.tray.plist" \
  "$pkgroot/Library/LaunchAgents/in.varunsv.dosehearth.tray.plist"
sed -e "s/@@VERSION@@/$apple_version/g" -e "s/@@BUILD_NUMBER@@/$build_number/g" \
  "$repo_root/packaging/macos/tray-info.plist" \
  > "$pkgroot/Applications/DoseHearth Server.app/Contents/Info.plist"
iconset="$stage/dosehearth.iconset"
mkdir -p "$iconset"
for size in 16 32 128 256 512; do
  double=$((size * 2))
  sips -z "$size" "$size" "$repo_root/packaging/branding/dosehearth-icon.png" \
    --out "$iconset/icon_${size}x${size}.png" >/dev/null
  sips -z "$double" "$double" "$repo_root/packaging/branding/dosehearth-icon.png" \
    --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" \
  -o "$pkgroot/Applications/DoseHearth Server.app/Contents/Resources/dosehearth.icns"
chmod 0755 \
  "$pkgroot/Library/Application Support/DoseHearth/runtime/dosehearth-server" \
  "$pkgroot/Applications/DoseHearth Server.app/Contents/MacOS/dosehearth-tray" \
  "$pkgroot/usr/local/bin/dosehearth"

application_identity=${APPLE_APPLICATION_IDENTITY:-}
installer_identity=${APPLE_INSTALLER_IDENTITY:-}
if { [ -n "$application_identity" ] && [ -z "$installer_identity" ]; } || \
   { [ -z "$application_identity" ] && [ -n "$installer_identity" ]; }; then
  printf 'Both Apple application and installer identities must be configured.\n' >&2
  exit 1
fi

label=-UNSIGNED
if [ -n "$application_identity" ]; then
  label=
  codesign --force --options runtime --timestamp --sign "$application_identity" \
    "$pkgroot/Library/Application Support/DoseHearth/runtime/dosehearth-server"
  codesign --force --deep --options runtime --timestamp --sign "$application_identity" \
    "$pkgroot/Applications/DoseHearth Server.app"
else
  cp "$repo_root/packaging/EARLY-RELEASE-NOTICE.md" "$resources/"
fi

component="$stage/DoseHearth-component.pkg"
chmod 0755 "$repo_root/packaging/macos/postinstall"
pkgbuild \
  --root "$pkgroot" \
  --scripts "$repo_root/packaging/macos" \
  --identifier in.varunsv.dosehearth.server \
  --version "$package_version" \
  --install-location / \
  "$component"

sed "s/@@VERSION@@/$package_version/g" "$repo_root/packaging/macos/Distribution.xml" \
  > "$stage/Distribution.xml"
cp "$repo_root/packaging/branding/macos-background.png" "$resources/"
cp "$repo_root/packaging/macos/welcome.html" "$resources/"
cp "$repo_root/packaging/macos/license.html" "$resources/"

unsigned_pkg="$stage/DoseHearth-unsigned.pkg"
productbuild \
  --distribution "$stage/Distribution.xml" \
  --resources "$resources" \
  --package-path "$stage" \
  "$unsigned_pkg"

pkg="$output_dir/DoseHearth-Server-$version-macos-$architecture$label.pkg"
if [ -n "$installer_identity" ]; then
  productsign --sign "$installer_identity" "$unsigned_pkg" "$pkg"
else
  mv "$unsigned_pkg" "$pkg"
fi

portable="$stage/DoseHearth-Server-$version-macos-$architecture$label"
mkdir -p "$portable/runtime"
cp "$runtime_dir/dosehearth-server" "$portable/runtime/"
cp "$runtime_dir/dosehearth-tray" "$portable/runtime/"
cp "$repo_root/packaging/native/dosehearth" "$portable/"
cp "$repo_root/packaging/README-NATIVE.md" "$portable/"
cp "$repo_root/LICENSE.md" "$portable/"
if [ -z "$application_identity" ]; then
  cp "$repo_root/packaging/EARLY-RELEASE-NOTICE.md" "$portable/"
fi
ditto -c -k --sequesterRsrc --keepParent "$portable" "$portable.zip"
mv "$portable.zip" "$output_dir/"

rm -rf "$stage"
