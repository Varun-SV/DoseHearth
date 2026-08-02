from __future__ import annotations

import importlib.util
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

MODULE_PATH = (
    Path(__file__).resolve().parents[1] / "release" / "configure_flutter_platforms.py"
)
SPEC = importlib.util.spec_from_file_location("dosehearth_flutter_platforms", MODULE_PATH)
assert SPEC and SPEC.loader
flutter_platforms = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = flutter_platforms
SPEC.loader.exec_module(flutter_platforms)


class FlutterPlatformConfigurationTests(unittest.TestCase):
    def test_android_uses_release_key_and_dosehearth_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            mobile = Path(temporary)
            gradle = mobile / "android/app/build.gradle.kts"
            gradle.parent.mkdir(parents=True)
            gradle.write_text(
                """plugins {
}
android {
    namespace = "in.varunsv.dosehearth_mobile"
    defaultConfig { applicationId = "in.varunsv.dosehearth_mobile" }
    buildTypes {
        release {
            signingConfig = signingConfigs.getByName("debug")
        }
    }
}
""",
                encoding="utf-8",
            )
            manifest = mobile / "android/app/src/main/AndroidManifest.xml"
            manifest.parent.mkdir(parents=True)
            manifest.write_text(
                '<application android:label="dosehearth_mobile" />\n', encoding="utf-8"
            )
            for density in ("mdpi", "hdpi", "xhdpi", "xxhdpi", "xxxhdpi"):
                (mobile / f"android/app/src/main/res/mipmap-{density}").mkdir(parents=True)

            signing = {
                "ANDROID_KEYSTORE_PASSWORD": "store:=pass",
                "ANDROID_KEY_PASSWORD": "key-pass",
                "ANDROID_KEY_ALIAS": "dosehearth",
            }
            with patch.dict("os.environ", signing, clear=False):
                flutter_platforms.configure_android(
                    mobile, mobile / "private/dosehearth-release.jks"
                )

            generated = gradle.read_text(encoding="utf-8")
            self.assertIn('signingConfigs.getByName("release")', generated)
            self.assertIn("in.varunsv.dosehearth", generated)
            properties = (mobile / "android/key.properties").read_text(encoding="utf-8")
            self.assertIn(r"storePassword=store\:\=pass", properties)

    def test_ios_sets_identity_profile_and_export_options(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            mobile = Path(temporary)
            project = mobile / "ios/Runner.xcodeproj/project.pbxproj"
            project.parent.mkdir(parents=True)
            project.write_text(
                (
                    "PRODUCT_BUNDLE_IDENTIFIER = in.varunsv.dosehearthMobile;\n"
                    + ('CURRENT_PROJECT_VERSION = "$(FLUTTER_BUILD_NUMBER)";\n' * 3)
                ),
                encoding="utf-8",
            )
            info_path = mobile / "ios/Runner/Info.plist"
            info_path.parent.mkdir(parents=True)
            with info_path.open("wb") as handle:
                plistlib.dump(
                    {"CFBundleDisplayName": "Dosehearth Mobile", "CFBundleName": "dosehearth_mobile"},
                    handle,
                )
            icon_destination = mobile / "ios/Runner/Assets.xcassets/AppIcon.appiconset"
            icon_destination.mkdir(parents=True)
            export_options = mobile / "ExportOptions.plist"

            with patch.dict(
                "os.environ",
                {"APPLE_TEAM_ID": "ABC123DE45", "IOS_PROFILE_NAME": "DoseHearth App Store"},
                clear=False,
            ):
                flutter_platforms.configure_ios(mobile, export_options)

            generated = project.read_text(encoding="utf-8")
            self.assertIn("PRODUCT_BUNDLE_IDENTIFIER = in.varunsv.dosehearth;", generated)
            self.assertEqual(generated.count("DEVELOPMENT_TEAM = ABC123DE45;"), 3)
            with export_options.open("rb") as handle:
                options = plistlib.load(handle)
            self.assertEqual(options["teamID"], "ABC123DE45")
            self.assertEqual(
                options["provisioningProfiles"],
                {"in.varunsv.dosehearth": "DoseHearth App Store"},
            )


if __name__ == "__main__":
    unittest.main()
