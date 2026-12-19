#!/bin/sh
# Build the optional Android display on a development machine. Never runs on OpenWrt.
set -eu
cd "$(dirname "$0")"/../..
umask 077
sdk=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
: "${sdk:?Set ANDROID_HOME to an Android SDK with platform and build tools 35}"
tools="$sdk/build-tools/35.0.0"
mkdir -p dist/android
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
(
    unset TV_KEY_PASS TV_KEYSTORE TV_KEY_ALIAS
    gradle -p companion/tv --no-daemon --console plain "$@" lintRelease assembleRelease
)
unsigned=companion/tv/build/outputs/apk/release/ConsoleLiveTV-release-unsigned.apk
test -f "$unsigned"
key=${TV_KEYSTORE:-}
alias=${TV_KEY_ALIAS:-display}
if [ -z "$key" ]; then
    key="$tmp/display.p12"
    TV_KEY_PASS=$(openssl rand -hex 24)
    export TV_KEY_PASS
    keytool -genkeypair -keystore "$key" -alias "$alias" -storetype PKCS12 \
        -storepass:env TV_KEY_PASS -keypass:env TV_KEY_PASS -keyalg RSA \
        -keysize 3072 -validity 7300 -dname "CN=ConsoleLive Local Display"
    echo 'Temporary Android signing key. A later rebuild will require uninstalling this app first.'
else
    : "${TV_KEY_PASS:?Supply the keystore and private key password via TV_KEY_PASS}"
fi
name=ConsoleLive-TV.apk
"$tools/apksigner" sign --ks "$key" --ks-key-alias "$alias" --ks-pass env:TV_KEY_PASS \
    --key-pass env:TV_KEY_PASS --v4-signing-enabled false --out "$tmp/$name" "$unsigned"
unset TV_KEY_PASS
"$tools/apksigner" verify -v --print-certs "$tmp/$name"
"$tools/zipalign" -c 4 "$tmp/$name"
"$tools/aapt2" dump badging "$tmp/$name" > "$tmp/badging"
grep -F "package: name='org.consolelive.display'" "$tmp/badging"
grep -F "minSdkVersion:'26'" "$tmp/badging"
grep -F "targetSdkVersion:'35'" "$tmp/badging"
grep -F "leanback-launchable-activity: name='org.consolelive.display.MainActivity'" "$tmp/badging"
if grep -q 'application-debuggable' "$tmp/badging"; then exit 1; fi
sed -n "s/^uses-permission: name='\([^']*\)'.*/\1/p" "$tmp/badging" | LC_ALL=C sort > "$tmp/granted"
cat > "$tmp/expected" <<'EOF_PERMISSIONS'
android.permission.ACCESS_NETWORK_STATE
android.permission.FOREGROUND_SERVICE
android.permission.FOREGROUND_SERVICE_SPECIAL_USE
android.permission.INTERNET
android.permission.POST_NOTIFICATIONS
android.permission.SYSTEM_ALERT_WINDOW
EOF_PERMISSIONS
diff -u "$tmp/expected" "$tmp/granted"
install -m 0644 "$tmp/$name" "dist/android/$name"
(cd dist/android && sha256sum "$name" > "$name.sha256" && sha256sum -c "$name.sha256")
