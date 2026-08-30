# Android Bring-Up

## 1. Connect The Phone

Enable developer options and USB debugging on the Android phone, then connect it with a data-capable
USB cable.

```bash
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli doctor
```

The first run should trigger an authorization prompt on the phone. Tap allow.

If `doctor` says `No authorized Android device found`:

1. Unlock the phone and keep the screen on.
2. Use a data-capable USB cable, not a charge-only cable.
3. In the phone notification shade, change USB mode to `File Transfer` / `MTP` if available.
4. Toggle `USB debugging` off and on again.
5. Tap `Revoke USB debugging authorizations`, reconnect the cable, then tap `Allow` on the RSA
   fingerprint prompt.
6. Run:

```bash
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb kill-server
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb start-server
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb devices -l
```

The expected output should include one line ending in `device`, not `unauthorized` and not just the
header.

### Wireless Debugging Fallback

If USB still shows only the header, use Android wireless debugging:

1. Connect the phone and Mac to the same Wi-Fi.
2. On the phone, open `Developer options -> Wireless debugging`.
3. Tap `Pair device with pairing code`.
4. Run the command shown by the phone:

```bash
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb pair PHONE_IP:PAIR_PORT
```

Enter the pairing code.

5. Connect to the debugging port shown on the previous Wireless debugging screen:

```bash
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb connect PHONE_IP:DEBUG_PORT
/Users/zcrush/Desktop/wellphone/tools/platform-tools/adb devices -l
```

The connected device should end with `device`.

## 2. Inspect Display Support

```bash
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli displays
```

Look for display ids. Physical display is usually `0`; the agent must use a non-zero display id.

## 3. Create A Virtual Display

On the tested nubia NX712J, `input -d` and `screencap -d` exist, but
`cmd display create-virtual-display` is not available. Use scrcpy 4.1+ as the display creator:

```bash
PYTHONPATH=src:vendor/Open-AutoGLM \
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli start-scrcpy-display \
  --width 1080 \
  --height 1920 \
  --density 420 \
  --record /tmp/wellphone_scrcpy_display.mkv
```

Keep this process running. It prints a line like:

```text
[server] INFO: New display: 1080x1920/420 (id=2)
```

Use that id in later commands, or omit `--display-id` so Wellphone auto-selects the current scrcpy
virtual display. If Android refuses to `screencap` the scrcpy virtual display, use `--scrcpy-snapshot`
so Wellphone captures the current display through a short scrcpy recording.

### Shell-Created Display, If Supported

```bash
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli create-display \
  --name wellphone \
  --width 1080 \
  --height 1920 \
  --density 420
```

If the command is unsupported on the device, use an emulator with multi-display support for the
first MVP, or replace this shell-created display with an app-hosted `DisplayManager#createVirtualDisplay`
container.

## 4. Smoke Test The Display

```bash
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli launch-url \
  --url https://example.com

/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli snapshot \
  --scrcpy-snapshot \
  --output /tmp/wellphone_display.png
```

Then run `doctor` again. It should report support for:

- `am --display`
- `input -d`
- `screencap -d`
- `cmd display`

## 5. Run AutoGLM

```bash
PHONE_AGENT_API_KEY=sk-... \
/Users/zcrush/.cache/codex-runtimes/codex-primary-runtime/dependencies/python/bin/python3 -m wellphone.cli run \
  --scrcpy-snapshot \
  --task "Open the browser, search for a nearby coffee shop, and finish with the first result name."
```

During the demo, keep typing or browsing on the physical display. The agent should only interact
with the virtual display.
