#!/bin/bash
set -euo pipefail

usage() {
  printf 'Usage: %s VERSION ARCH RUNTIME_DIR OUTPUT_DIR\n' "$0" >&2
  exit 2
}

[ "$#" -eq 4 ] || usage
version=$1
architecture=$2
runtime_dir=$(cd "$3" && pwd)
output_dir=$4
repo_root=$(cd "$(dirname "$0")/../.." && pwd)

case "$architecture" in
  x64)
    nfpm_arch=amd64
    deb_arch=amd64
    rpm_arch=x86_64
    archlinux_arch=x86_64
    ;;
  arm64)
    nfpm_arch=arm64
    deb_arch=arm64
    rpm_arch=aarch64
    archlinux_arch=aarch64
    ;;
  *) usage ;;
esac

command -v nfpm >/dev/null 2>&1 || {
  printf 'nfpm is required to build Linux packages.\n' >&2
  exit 1
}
command -v python3 >/dev/null 2>&1 || {
  printf 'python3 is required to build the Arch PKGBUILD bundle.\n' >&2
  exit 1
}

# Normalize the executable bits for every helper this builder consumes. Keep
# this inside the builder so normal CI and the real release workflow have the
# same safety net even when a checkout does not preserve tracked permissions.
chmod 0755 \
  "$repo_root/packaging/native/dosehearth" \
  "$repo_root"/packaging/linux/*.sh \
  "$repo_root"/packaging/arch/*.sh

mkdir -p "$output_dir"
output_dir=$(cd "$output_dir" && pwd)
stage="$repo_root/dist/native"
portable="$output_dir/DoseHearth-Server-$version-linux-$architecture-UNSIGNED"
rm -rf "$stage" "$portable"
mkdir -p "$stage/runtime" "$portable/runtime"
cp "$runtime_dir/dosehearth-server" "$stage/runtime/"
cp "$runtime_dir/dosehearth-server" "$portable/runtime/"
cp "$repo_root/packaging/native/dosehearth" "$portable/"
cp "$repo_root/packaging/README-NATIVE.md" "$portable/"
cp "$repo_root/packaging/EARLY-RELEASE-NOTICE.md" "$portable/"
cp "$repo_root/LICENSE.md" "$portable/"
chmod 0755 "$portable/dosehearth" "$portable/runtime/"*

cd "$repo_root"
VERSION=$version NFPM_ARCH=$nfpm_arch nfpm package \
  --config "$repo_root/packaging/linux/nfpm.yaml" \
  --packager deb \
  --target "$output_dir/DoseHearth-Server-$version-linux-$architecture-UNSIGNED-$deb_arch.deb"
VERSION=$version NFPM_ARCH=$nfpm_arch nfpm package \
  --config "$repo_root/packaging/linux/nfpm.yaml" \
  --packager rpm \
  --target "$output_dir/DoseHearth-Server-$version-linux-$architecture-UNSIGNED-$rpm_arch.rpm"
arch_package="$output_dir/DoseHearth-Server-$version-linux-$architecture-UNSIGNED-$archlinux_arch.pkg.tar.zst"
VERSION=$version NFPM_ARCH=$nfpm_arch nfpm package \
  --config "$repo_root/packaging/arch/nfpm.yaml" \
  --packager archlinux \
  --target "$arch_package"

package_files=$(tar --zstd -tf "$arch_package")
if ! grep -Fxq 'usr/share/doc/dosehearth-server/README-NATIVE.md' <<<"$package_files"; then
  printf 'Arch package is missing the native package README.\n' >&2
  exit 1
fi
if grep -Fxq 'usr/share/doc/dosehearth-server/README-SETUP.md' <<<"$package_files"; then
  printf 'Arch package unexpectedly contains the Docker setup README.\n' >&2
  exit 1
fi

pkginfo_arch=$(tar --zstd -xOf "$arch_package" .PKGINFO | sed -n 's/^arch = //p')
if [ "$pkginfo_arch" != "$archlinux_arch" ]; then
  printf 'Arch package metadata has architecture %s; expected %s.\n' \
    "$pkginfo_arch" "$archlinux_arch" >&2
  exit 1
fi

tar --sort=name --owner=0 --group=0 --numeric-owner --mtime='UTC 1970-01-01' \
  -czf "$portable.tar.gz" -C "$output_dir" "$(basename "$portable")"
python3 "$repo_root/scripts/release/build_arch_pkgbuild_bundle.py" \
  --version "$version" \
  --architecture "$architecture" \
  --portable-archive "$portable.tar.gz" \
  --output-dir "$output_dir" >/dev/null
test -s "$arch_package"
test -s "$output_dir/DoseHearth-Server-$version-linux-$architecture-PKGBUILD.tar"
rm -rf "$portable" "$stage"
