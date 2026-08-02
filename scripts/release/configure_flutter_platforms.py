#!/usr/bin/env python3
"""Apply DoseHearth identifiers and release signing to generated Flutter platforms."""

from __future__ import annotations

import argparse
import os
import plistlib
import re
import shutil
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BUNDLE_ID = "in.varunsv.dosehearth"


def escape_properties_value(value: str) -> str:
    escaped = value.replace("\\", "\\\\")
    escaped = escaped.replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r")
    for character in ("=", ":", "#", "!"):
        escaped = escaped.replace(character, f"\\{character}")
    if escaped.startswith(" "):
        escaped = "\\" + escaped
    return escaped


def configure_android(mobile: Path, keystore_path: Path) -> None:
    gradle = mobile / "android/app/build.gradle.kts"
    generated = gradle.read_text(encoding="utf-8")
    original_namespace = "in.varunsv.dosehearth_mobile"
    generated = generated.replace(original_namespace, BUNDLE_ID)
    marker = "plugins {"
    signing_header = """import java.util.Properties
import java.io.FileInputStream

val keystoreProperties = Properties()
val keystorePropertiesFile = rootProject.file("key.properties")
if (!keystorePropertiesFile.exists()) {
    error("android/key.properties is required for release builds")
}
keystoreProperties.load(FileInputStream(keystorePropertiesFile))

"""
    if marker not in generated:
        raise ValueError(f"could not identify the plugins block in {gradle}")
    generated = generated.replace(marker, signing_header + marker, 1)
    build_marker = "    buildTypes {"
    signing_block = """    signingConfigs {
        create("release") {
            keyAlias = keystoreProperties["keyAlias"] as String
            keyPassword = keystoreProperties["keyPassword"] as String
            storeFile = file(keystoreProperties["storeFile"] as String)
            storePassword = keystoreProperties["storePassword"] as String
        }
    }

"""
    if build_marker not in generated:
        raise ValueError(f"could not identify the buildTypes block in {gradle}")
    generated = generated.replace(build_marker, signing_block + build_marker, 1)
    debug_signing = 'signingConfig = signingConfigs.getByName("debug")'
    if debug_signing not in generated:
        raise ValueError(f"generated Flutter release signing placeholder changed in {gradle}")
    generated = generated.replace(
        debug_signing,
        'signingConfig = signingConfigs.getByName("release")',
        1,
    )
    gradle.write_text(generated, encoding="utf-8")

    secret_names = ("ANDROID_KEYSTORE_PASSWORD", "ANDROID_KEY_PASSWORD", "ANDROID_KEY_ALIAS")
    missing = [name for name in secret_names if not os.getenv(name)]
    if missing:
        raise ValueError(f"missing Android signing environment: {', '.join(missing)}")
    properties = mobile / "android/key.properties"
    properties.write_text(
        "\n".join(
            (
                f"storePassword={escape_properties_value(os.environ['ANDROID_KEYSTORE_PASSWORD'])}",
                f"keyPassword={escape_properties_value(os.environ['ANDROID_KEY_PASSWORD'])}",
                f"keyAlias={escape_properties_value(os.environ['ANDROID_KEY_ALIAS'])}",
                f"storeFile={escape_properties_value(keystore_path.as_posix())}",
            )
        )
        + "\n",
        encoding="utf-8",
    )
    manifest = mobile / "android/app/src/main/AndroidManifest.xml"
    content = manifest.read_text(encoding="utf-8").replace(
        'android:label="dosehearth_mobile"', 'android:label="DoseHearth"'
    )
    manifest.write_text(content, encoding="utf-8")
    for density in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
        source = REPO_ROOT / f"packaging/mobile/android/mipmap-{density}/ic_launcher.png"
        destination = mobile / f"android/app/src/main/res/mipmap-{density}/ic_launcher.png"
        shutil.copy2(source, destination)


def configure_ios(mobile: Path, export_options: Path | None = None) -> None:
    project = mobile / "ios/Runner.xcodeproj/project.pbxproj"
    content = project.read_text(encoding="utf-8")
    content = content.replace("in.varunsv.dosehearthMobile", BUNDLE_ID)
    content = content.replace("in.varunsv.dosehearth_mobile", BUNDLE_ID)
    team_id = os.getenv("APPLE_TEAM_ID")
    profile_name = os.getenv("IOS_PROFILE_NAME")
    if bool(team_id) != bool(profile_name):
        raise ValueError("APPLE_TEAM_ID and IOS_PROFILE_NAME must be supplied together")
    if team_id and profile_name:
        if re.fullmatch(r"[A-Z0-9]{10}", team_id) is None:
            raise ValueError("APPLE_TEAM_ID must contain 10 uppercase letters or digits")
        if any(ord(character) < 32 for character in profile_name):
            raise ValueError("IOS_PROFILE_NAME contains a control character")
        escaped_profile = profile_name.replace("\\", "\\\\").replace('"', '\\"')
        signing_marker = 'CURRENT_PROJECT_VERSION = "$(FLUTTER_BUILD_NUMBER)";'
        signing_settings = "\n".join(
            (
                signing_marker,
                "\t\t\t\tCODE_SIGN_STYLE = Manual;",
                f"\t\t\t\tDEVELOPMENT_TEAM = {team_id};",
                f'\t\t\t\tPROVISIONING_PROFILE_SPECIFIER = "{escaped_profile}";',
            )
        )
        if content.count(signing_marker) != 3:
            raise ValueError("generated Flutter Runner signing blocks changed")
        content = content.replace(signing_marker, signing_settings)
    project.write_text(content, encoding="utf-8")
    plist = mobile / "ios/Runner/Info.plist"
    with plist.open("rb") as handle:
        info = plistlib.load(handle)
    info["CFBundleDisplayName"] = "DoseHearth"
    info["CFBundleName"] = "DoseHearth"
    with plist.open("wb") as handle:
        plistlib.dump(info, handle, sort_keys=False)
    if export_options is not None:
        if not team_id or not profile_name:
            raise ValueError("iOS export options require signing configuration")
        template = REPO_ROOT / "packaging/mobile/ExportOptions.plist"
        with template.open("rb") as handle:
            options = plistlib.load(handle)
        options["teamID"] = team_id
        options["provisioningProfiles"] = {BUNDLE_ID: profile_name}
        export_options.parent.mkdir(parents=True, exist_ok=True)
        with export_options.open("wb") as handle:
            plistlib.dump(options, handle, sort_keys=False)
    source_icons = REPO_ROOT / "packaging/mobile/ios/AppIcon.appiconset"
    destination_icons = mobile / "ios/Runner/Assets.xcassets/AppIcon.appiconset"
    shutil.rmtree(destination_icons)
    shutil.copytree(source_icons, destination_icons)


def install_brand_assets(mobile: Path) -> None:
    icon = REPO_ROOT / "packaging/branding/dosehearth-icon.png"
    destination = mobile / "assets/branding/dosehearth-icon.png"
    destination.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(icon, destination)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--mobile-dir", type=Path, default=REPO_ROOT / "mobile")
    parser.add_argument("--android-keystore", type=Path)
    parser.add_argument("--export-options", type=Path)
    parser.add_argument("--android", action="store_true")
    parser.add_argument("--ios", action="store_true")
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    mobile = args.mobile_dir.resolve()
    if not args.android and not args.ios:
        raise ValueError("select --android, --ios, or both")
    install_brand_assets(mobile)
    if args.android:
        if args.android_keystore is None:
            raise ValueError("--android-keystore is required with --android")
        configure_android(mobile, args.android_keystore.resolve())
    if args.ios:
        configure_ios(
            mobile,
            args.export_options.resolve() if args.export_options else None,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
