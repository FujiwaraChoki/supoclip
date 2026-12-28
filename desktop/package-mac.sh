#!/bin/sh
# Builds SupoClip for both kinds of Mac and packs it as target/dist/SupoClip-mac.dmg.
#
# Without settings it is signed for nobody, and macOS asks before it opens it. For a release without that question:
#   SIGN_IDENTITY   the name of a "Developer ID Application" certificate in the keychain
#   NOTARY_PROFILE  what `xcrun notarytool store-credentials` saved
set -eu
cd "$(dirname "$0")"
dist=target/dist
app=$dist/SupoClip.app
program=$app/Contents/MacOS/supoclip-desktop

for arch in aarch64 x86_64; do
    hayai build --target "$arch-apple-darwin"
    cp "$program" "$dist/program-$arch"
done
lipo -create "$dist/program-aarch64" "$dist/program-x86_64" -output "$program"

if [ -n "${SIGN_IDENTITY:-}" ]; then
    codesign --force --options runtime --timestamp --sign "$SIGN_IDENTITY" "$app"
else
    codesign --force --sign - "$app"
fi
codesign --verify --strict "$app"

folder=$(mktemp -d)
cp -R "$app" "$folder/"
ln -s /Applications "$folder/Applications"
hdiutil create -quiet -ov -volname SupoClip -srcfolder "$folder" -format UDZO "$dist/SupoClip-mac.dmg"

if [ -n "${SIGN_IDENTITY:-}" ]; then
    codesign --timestamp --sign "$SIGN_IDENTITY" "$dist/SupoClip-mac.dmg"
fi
if [ -n "${NOTARY_PROFILE:-}" ]; then
    xcrun notarytool submit "$dist/SupoClip-mac.dmg" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$dist/SupoClip-mac.dmg"
fi
echo "$dist/SupoClip-mac.dmg"
