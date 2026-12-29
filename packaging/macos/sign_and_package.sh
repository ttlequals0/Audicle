#!/usr/bin/env bash
# Signs dist/Audicle.app inside-out with the hardened runtime, builds the DMG, and notarizes when credentials are set.
#   SIGN_IDENTITY   Developer ID Application identity name or SHA-1; default "-" is ad-hoc (runs on this Mac only)
#   notarization    either NOTARY_PROFILE (a notarytool keychain profile name)
#                   or NOTARY_KEY_ID + NOTARY_ISSUER_ID + NOTARY_KEY_P8_BASE64 (App Store Connect API key)
# Nothing is read from files in the repo.
set -euo pipefail
# shellcheck disable=SC1091
. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"

require_mac_arm64
require_cmd codesign hdiutil ditto xcrun
[ -d "$APP" ] || die "run packaging/macos/build_app.sh first"
[ -x "$APP/Contents/MacOS/$APP_NAME" ] || die "$APP has no launcher executable"

IDENTITY=${SIGN_IDENTITY:--}
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT

if [ "$IDENTITY" = "-" ]; then
  echo "SIGN_IDENTITY unset or '-': ad-hoc signing, no notarization. The result runs on this Mac only."
  SIGN=(codesign --force --timestamp=none --options runtime --sign -)
else
  SIGN=(codesign --force --timestamp --options runtime --sign "$IDENTITY")
fi

macho_files "$APP" | tr '\0' '\n' > "$TMP/all.txt"
# numba and cffi in the Python stack generate machine code at run time, so python gets the JIT entitlements;
# the Node runtime that ships in the Playwright wheel (the render service's driver) runs V8, so it does too.
LAUNCHER=$APP/Contents/MacOS/$APP_NAME
{
  echo "$RES/python/bin/python$PBS_PYTHON_MINOR"
  echo "$RES/python/lib/python$PBS_PYTHON_MINOR/site-packages/playwright/driver/node"
} > "$TMP/jit.txt"
while IFS= read -r f; do
  grep -qxF "$f" "$TMP/all.txt" || die "missing JIT binary $f"
done < "$TMP/jit.txt"
grep -qxF "$LAUNCHER" "$TMP/all.txt" || die "missing launcher $LAUNCHER"
grep -vxF -f "$TMP/jit.txt" -e "$LAUNCHER" "$TMP/all.txt" > "$TMP/regular.txt" || true

# Mach-O files first, the bundle last.
tr '\n' '\0' < "$TMP/regular.txt" | xargs -0 -P 4 -n 25 "${SIGN[@]}" --entitlements "$MAC_DIR/entitlements.plist"
tr '\n' '\0' < "$TMP/jit.txt" | xargs -0 -n 25 "${SIGN[@]}" --entitlements "$MAC_DIR/entitlements-jit.plist"
"${SIGN[@]}" --entitlements "$MAC_DIR/entitlements.plist" "$LAUNCHER"
"${SIGN[@]}" --entitlements "$MAC_DIR/entitlements.plist" "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"

notarize() {
  local file=$1 out
  out=$(xcrun notarytool submit "$file" "${NOTARY_AUTH[@]}" --wait)
  echo "$out"
  grep -q 'status: Accepted' <<<"$out" || die "notarization of $file was not accepted"
}

NOTARIZE=0
if [ "$IDENTITY" != "-" ]; then
  if [ -n "${NOTARY_PROFILE:-}" ]; then
    NOTARIZE=1
    NOTARY_AUTH=(--keychain-profile "$NOTARY_PROFILE")
  elif [ -n "${NOTARY_KEY_ID:-}" ] && [ -n "${NOTARY_ISSUER_ID:-}" ] && [ -n "${NOTARY_KEY_P8_BASE64:-}" ]; then
    NOTARIZE=1
    printf '%s' "$NOTARY_KEY_P8_BASE64" | base64 --decode > "$TMP/notary.p8"
    NOTARY_AUTH=(--key "$TMP/notary.p8" --key-id "$NOTARY_KEY_ID" --issuer "$NOTARY_ISSUER_ID")
  else
    echo "warning: signed with a Developer ID but no notarization credentials are set; Gatekeeper will reject the app on other Macs" >&2
  fi
fi

if [ "$NOTARIZE" = 1 ]; then
  ditto -c -k --keepParent "$APP" "$TMP/$APP_NAME.zip"
  notarize "$TMP/$APP_NAME.zip"
  xcrun stapler staple "$APP"
fi

DMG=$ROOT/dist/$APP_NAME-$APP_VERSION-arm64.dmg
STAGE=$TMP/stage
mkdir -p "$STAGE"
ditto "$APP" "$STAGE/$APP_NAME.app"
ln -s /Applications "$STAGE/Applications"
rm -f "$DMG"
hdiutil create -volname "$APP_NAME" -srcfolder "$STAGE" -fs HFS+ -format UDZO -ov "$DMG"
if [ "$IDENTITY" != "-" ]; then
  codesign --force --timestamp --sign "$IDENTITY" "$DMG"
fi

if [ "$NOTARIZE" = 1 ]; then
  notarize "$DMG"
  xcrun stapler staple "$DMG"
  spctl --assess --type exec --verbose=2 "$APP"
fi

echo "wrote $DMG"
