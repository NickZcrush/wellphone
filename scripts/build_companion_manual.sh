#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP="$ROOT/android-companion/app"
SDK="${ANDROID_HOME:-/Users/zcrush/Library/Android/sdk}"
BUILD_TOOLS="$SDK/build-tools/36.0.0"
ANDROID_JAR="$SDK/platforms/android-37.0/android.jar"
JAVAC="/Applications/Android Studio.app/Contents/jbr/Contents/Home/bin/javac"
export JAVA_HOME="/Applications/Android Studio.app/Contents/jbr/Contents/Home"
OUT="$APP/build/manual"
GEN="$OUT/gen"
CLASSES="$OUT/classes"
DEX="$OUT/dex"
RES_ZIP="$OUT/res.zip"
UNSIGNED="$OUT/app-unsigned.apk"
ALIGNED="$OUT/app-aligned.apk"
FINAL="$APP/build/outputs/apk/debug/app-debug.apk"

rm -rf "$OUT"
mkdir -p "$GEN" "$CLASSES" "$DEX" "$(dirname "$FINAL")"

"$BUILD_TOOLS/aapt2" compile --dir "$APP/src/main/res" -o "$RES_ZIP"
"$BUILD_TOOLS/aapt2" link \
  -I "$ANDROID_JAR" \
  --manifest "$APP/src/main/AndroidManifest.xml" \
  --java "$GEN" \
  --min-sdk-version 30 \
  --target-sdk-version 37 \
  --version-code 1 \
  --version-name 0.1.0 \
  -o "$UNSIGNED" \
  "$RES_ZIP"

"$JAVAC" \
  --release 17 \
  -classpath "$ANDROID_JAR" \
  -d "$CLASSES" \
  $(find "$APP/src/main/java" "$GEN" -name '*.java' | sort)

"$BUILD_TOOLS/d8" \
  --min-api 30 \
  --lib "$ANDROID_JAR" \
  --output "$DEX" \
  $(find "$CLASSES" -name '*.class' | sort)

cp "$UNSIGNED" "$OUT/app-with-dex.apk"
(cd "$DEX" && zip -q -r "$OUT/app-with-dex.apk" classes.dex)
"$BUILD_TOOLS/zipalign" -f -p 4 "$OUT/app-with-dex.apk" "$ALIGNED"
"$BUILD_TOOLS/apksigner" sign \
  --ks "$HOME/.android/debug.keystore" \
  --ks-pass pass:android \
  --key-pass pass:android \
  --out "$FINAL" \
  "$ALIGNED"

echo "$FINAL"
