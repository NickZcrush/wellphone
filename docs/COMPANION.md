# Wellphone Companion

The companion app is the keyboard-isolation path for real-device demos.

Android exposes only one system IME/focus pipeline per user. A scrcpy virtual display can show another
app, but tapping an input field there may still disturb the physical-display soft keyboard. The
companion avoids that path by using an AccessibilityService to call `ACTION_SET_TEXT` on editable
nodes in the virtual display.

## Build And Install

Open `android-companion/` in Android Studio and run the `app` configuration on the connected phone.
Or build from that folder when Gradle/Android SDK are available:

```bash
./gradlew :app:assembleDebug
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb install -r app/build/outputs/apk/debug/app-debug.apk
```

Then enable the service on the phone:

```text
Settings -> Accessibility -> Wellphone Companion
```

Check the bridge:

```bash
PYTHONPATH=src:vendor/Open-AutoGLM \
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli companion-status
```

Expected:

```text
OK   companion installed
OK   companion accessibility
OK   companion service
```

## Runtime Mode

`run-with-scrcpy` uses `--text-input-mode companion` by default. In this mode:

- The user's physical-screen keyboard may stay open.
- scrcpy does not forward the Mac keyboard to Android.
- AutoGLM should use `Type` directly for text fields instead of tapping them first.
- Text is set through Accessibility, not the Android system IME.

Fallback modes:

- `--text-input-mode auto`: try companion first, then browser URL intent or old ADB text for ASCII.
- `--text-input-mode adb`: old display-scoped ADB text behavior.

The `auto` and `adb` modes are useful for debugging, but they are not the strict keyboard-isolation
path.
