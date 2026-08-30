# Wellphone Display-Isolated Agent

Wellphone is an Android phone-agent prototype for the assignment in `Wellphone _ Notion.pdf`.
It reuses Open-AutoGLM as the visual planner, but routes screenshots and input through a
virtual-display executor so the user can keep using the physical phone screen.

```text
Physical display              Virtual display                 Host process
----------------              ---------------                 ------------
User keeps typing/chatting     Task app / browser runs here    AutoGLM sees screenshots
No focus stealing              Agent taps/types here           Executor sends display-scoped input
Completion via notification    Result is persisted             Dashboard/logs show progress
```

## Current MVP Shape

- `vendor/Open-AutoGLM`: upstream AutoGLM-Phone planner code.
- `src/wellphone/virtual_display_device.py`: a display-scoped device factory compatible with
  Open-AutoGLM's `PhoneAgent`.
- `src/wellphone/autoglm_runner.py`: installs the virtual-display factory and runs AutoGLM.
- `src/wellphone/cli.py`: device probing, virtual-display helpers, and task execution CLI.

The first hardware target is an Android device/emulator where these shell features are present:

- `adb shell am start --display <DISPLAY_ID> ...`
- `adb shell input -d <DISPLAY_ID> ...`
- `adb shell screencap -d <DISPLAY_ID> -p`

Android versions and OEM ROMs differ, so run `doctor` first.

## Setup

```bash
python3 -m pip install -r requirements.txt
```

Install Android platform-tools so `adb` is on `PATH`, then connect an Android phone with USB
debugging enabled.

## Commands

```bash
# Check local dependencies and connected Android device support.
python3 -m wellphone.cli doctor

# List displays known to Android.
python3 -m wellphone.cli displays

# Preferred route for this device: create a scrcpy-backed virtual display.
# Keep this process running. It prints the new display id, for example: id=2.
# Keyboard forwarding is disabled by default; add --keyboard-mode sdk only when you intentionally
# want to type into the scrcpy window.
python3 -m wellphone.cli start-scrcpy-display \
  --width 1080 \
  --height 1920 \
  --density 420 \
  --record /tmp/wellphone_scrcpy_display.mkv \
  --always-on-top \
  --show-touches

# scrcpy controls in the virtual-display window:
# left click = tap, right click = Back, middle click = Home.
# Keyboard shortcuts also work: Alt/Command+b = Back, Alt/Command+h = Home.

# Launch an app or URL onto a display.
python3 -m wellphone.cli launch --package com.android.chrome
python3 -m wellphone.cli launch-url --url https://example.com

# Capture what AutoGLM will see on the virtual display.
python3 -m wellphone.cli snapshot \
  --scrcpy-snapshot \
  --output /tmp/wellphone_display.png

# Run AutoGLM against the virtual display.
PHONE_AGENT_API_KEY=sk-... python3 -m wellphone.cli run \
  --scrcpy-snapshot \
  --task "打开浏览器，搜索附近的咖啡店，并记录第一个结果"

# Safer one-command route: start scrcpy, keep it alive, and run AutoGLM on that display.
# Host keyboard forwarding is disabled; virtual-display input uses ADB/app intents so both sides can run.
PHONE_AGENT_API_KEY=sk-... python3 -m wellphone.cli run-with-scrcpy \
  --always-on-top \
  --show-touches \
  --foreground-notify \
  --task "打开浏览器，搜索附近的咖啡店，并记录第一个结果"

# Add --close-scrcpy-on-finish only when you want the old auto-close behavior.

# Test completion notifications without running AutoGLM.
python3 -m wellphone.cli notify-test --foreground-notify --message "Wellphone 任务完成测试"

# Test IME-safe input without running AutoGLM.
python3 -m wellphone.cli type-test --text "咖啡"

# Check the companion app that enables keyboard-isolated text insertion.
python3 -m wellphone.cli companion-status
```

## Design Notes

Direct Open-AutoGLM uses the foreground Android screen: `screencap`, `input tap`, `input text`,
and IME switching all target the user's active display/focus. That fails the assignment because it
steals the user's screen and keyboard.

This repo keeps AutoGLM's planner, but replaces the device backend:

- Screenshot source: virtual display instead of physical display.
- Input target: display-scoped `input -d <displayId>` instead of foreground input.
- Launch target: `am start --display <displayId>`.
- On devices where `screencap -d <displayId>` cannot capture a scrcpy virtual display, screenshots
  fall back to a short scrcpy recording of that display and extract the last frame via `ffmpeg`.
- Text input: defaults to the Wellphone companion AccessibilityService so Android's global IME is not
  opened for the virtual-display task. In fallback modes, browser Chinese searches use URL intents and
  ASCII can use display-scoped ADB text.
- Host keyboard isolation: scrcpy starts with `--keyboard=disabled` by default. The window remains
  clickable, but focused scrcpy windows do not forward laptop keyboard input to Android.
- Android soft-keyboard protection: the device backend does not switch IME and does not wait for the
  user's physical-display keyboard to close. Strict isolation requires companion text mode; old ADB
  text modes are kept only for debugging.
- Companion text mode: `run-with-scrcpy` defaults to `--text-input-mode companion`, which sends text to
  the Wellphone Android companion AccessibilityService instead of opening the Android system keyboard.
  See `docs/COMPANION.md`.

For the demo, pair this with a low-interruption completion receipt: host dashboard/log plus a final
Android notification or persisted task result. `wellphone.cli run` posts the final AutoGLM result to
the Android notification shade and the host desktop notification center by default; add
`--foreground-notify` to open the Android notification shade after posting, or use `--no-notify` to
disable notifications while debugging. `run-with-scrcpy` leaves the scrcpy display open after the
agent finishes unless `--close-scrcpy-on-finish` is set.
