#!/bin/sh
set -eu
cd "$(dirname "$0")/.."
root=$PWD
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT

if [ -x "$root/.venv/bin/python" ]; then
  python="$root/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  python=$(command -v python3)
elif command -v python >/dev/null 2>&1; then
  python=$(command -v python)
else
  echo "python not found" >&2
  exit 1
fi

version=$("$python" -c "import pathlib; ns={}; exec(pathlib.Path('packaging/version.py').read_text(), ns); print(ns['VERSION'])")

"$python" -m PyInstaller --clean --noconfirm --workpath "$stage/build" --distpath "$stage/bundle" packaging/WowCursor.spec

payload="$stage/payload"
mkdir -p "$payload"
app="$payload/WowCursor.app"
ditto "$stage/bundle/WowCursor.app" "$app"

# Ensure the release icon is the app icon.
if [ -f packaging/icons/app.icns ]; then
  mkdir -p "$app/Contents/Resources"
  cp packaging/icons/app.icns "$app/Contents/Resources/icon-windowed.icns"
  /usr/libexec/PlistBuddy -c "Set :CFBundleIconFile icon-windowed" "$app/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Add :CFBundleIconFile string icon-windowed" "$app/Contents/Info.plist"
fi

# Ad-hoc signatures change on every build, so macOS keeps the old permission
# switch and rejects the new app. Reuse one local certificate instead.
sign_dir="$root/dist/.signing"
sign_name="WowCursor Local"
sign_keychain="$sign_dir/wowcursor.keychain-db"
sign_pass="wowcursor-local"
mkdir -p "$sign_dir"
# Reuse any existing identity (including self-signed / untrusted) so the Team ID stays stable.
if ! security find-identity -p codesigning "$sign_keychain" 2>/dev/null | grep -q "$sign_name"; then
  security delete-keychain "$sign_keychain" 2>/dev/null || true
  security create-keychain -p "$sign_pass" "$sign_keychain"
  security set-keychain-settings -lut 21600 "$sign_keychain"
  security unlock-keychain -p "$sign_pass" "$sign_keychain"
  sign_tmp=$(mktemp -d)
  cat > "$sign_tmp/cert.conf" << EOF
[req]
distinguished_name = dn
x509_extensions = ext
prompt = no
[dn]
CN = $sign_name
[ext]
keyUsage = critical, digitalSignature
extendedKeyUsage = codeSigning
EOF
  openssl req -x509 -newkey rsa:2048 -keyout "$sign_tmp/key.pem" -out "$sign_tmp/cert.pem" -days 3650 -nodes -config "$sign_tmp/cert.conf"
  # Apple's security(1) still expects classic PKCS#12 crypto; OpenSSL 3 defaults break import.
  openssl pkcs12 -export \
    -inkey "$sign_tmp/key.pem" \
    -in "$sign_tmp/cert.pem" \
    -out "$sign_tmp/cert.p12" \
    -name "$sign_name" \
    -passout pass:"$sign_pass" \
    -certpbe PBE-SHA1-3DES \
    -keypbe PBE-SHA1-3DES \
    -macalg SHA1
  security import "$sign_tmp/cert.p12" -k "$sign_keychain" -P "$sign_pass" -T /usr/bin/codesign -A
  security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$sign_pass" "$sign_keychain" >/dev/null
  rm -rf "$sign_tmp"
fi
security unlock-keychain -p "$sign_pass" "$sign_keychain"
# codesign only sees keychains in the user search list, even with --keychain.
user_keychains=$(security list-keychains -d user | sed -E 's/^[[:space:]]*"|"$//g' | grep -vxF "$sign_keychain" || true)
# shellcheck disable=SC2086
security list-keychains -d user -s "$sign_keychain" $user_keychains >/dev/null
sign_id=$(security find-identity -p codesigning "$sign_keychain" | sed -n 's/.*"\(WowCursor Local\)".*/\1/p' | head -1)
if [ -z "$sign_id" ]; then
  echo "codesigning identity missing in $sign_keychain" >&2
  security find-identity -p codesigning "$sign_keychain" >&2 || true
  exit 1
fi
codesign --force --deep --sign "$sign_id" --keychain "$sign_keychain" "$app"
codesign --verify --deep --strict "$app"
"$app/Contents/MacOS/WowCursor" --check-tls

scripts="$stage/scripts"
mkdir -p "$scripts"
cp packaging/macos/scripts/preinstall "$scripts/preinstall"
chmod 755 "$scripts/preinstall"

pkg="$stage/WowCursor.pkg"
pkgbuild \
  --root "$payload" \
  --install-location /Applications \
  --scripts "$scripts" \
  --identifier com.alverlin.wowcursor \
  --version "$version" \
  --ownership recommended \
  "$pkg"

arch=$(lipo -archs "$app/Contents/MacOS/WowCursor" | awk '{print $1}')
mkdir -p "$root/dist"
outfile="$root/dist/WowCursor-$version-macOS-$arch.pkg"
mv "$pkg" "$outfile"
echo "$outfile"
