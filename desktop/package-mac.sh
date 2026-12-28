#!/bin/sh
# Builds SupoClip for both kinds of Mac and packs it as target/dist/SupoClip-mac.dmg.
#
# Without settings it is signed for nobody, and macOS asks before it opens it. For a release without that question:
#   SIGN_IDENTITY   the name of a "Developer ID Application" certificate in the keychain
#   NOTARY_PROFILE  what `xcrun notarytool store-credentials` saved, in NOTARY_KEYCHAIN if it is not the usual keychain
set -eu
cd "$(dirname "$0")"
dist=target/dist
app=$dist/SupoClip.app
program=$app/Contents/MacOS/supoclip-desktop

# Messages about a crash name source files. Without this they would show the folders of whoever built the app.
export RUSTFLAGS="--remap-path-prefix=$HOME=/home --remap-path-prefix=$(cd .. && pwd)=/supoclip"

for arch in aarch64 x86_64; do
    hayai build --target "$arch-apple-darwin"
    cp "$program" "$dist/program-$arch"
done
lipo -create "$dist/program-aarch64" "$dist/program-x86_64" -output "$program"
if grep -aqF "$HOME/" "$program"; then
    echo "The app contains paths from $HOME" >&2
    exit 1
fi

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
    xcrun notarytool submit "$dist/SupoClip-mac.dmg" --keychain-profile "$NOTARY_PROFILE" ${NOTARY_KEYCHAIN:+--keychain "$NOTARY_KEYCHAIN"} --wait
    xcrun stapler staple "$dist/SupoClip-mac.dmg"
fi
echo "$dist/SupoClip-mac.dmg"
