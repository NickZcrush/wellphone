# Architecture

## Why This Exists

Open-AutoGLM already provides the hard part of a phone agent planner: it looks at a mobile
screenshot, reasons about the UI, and emits actions like `Launch`, `Tap`, `Type`, `Swipe`, `Back`,
and `Finish`.

The assignment's hard part is different: the phone owner is actively using the same phone, so the
agent cannot operate the foreground display or switch the global keyboard.

## Boundary

This project treats AutoGLM as the planner and Wellphone as the executor isolation layer.

```text
AutoGLM PhoneAgent
  get_screenshot()
  get_current_app()
  execute(action)
        |
        v
Wellphone VirtualDisplayDeviceFactory
  screencap -d <displayId>
  am start --display <displayId>
  input -d <displayId> tap/swipe/text/keyevent
        |
        v
Android virtual/secondary display
```

## Demo Contract

The demo should prove three things at the same time:

1. The user can type or browse on the physical display.
2. The agent continues acting on a separate Android display id.
3. The result is externally verifiable through logs, dashboard, notification, or persisted data.

## Known Risks

- `cmd display create-virtual-display` is Android-build dependent.
- `input -d` and `screencap -d` support varies by API level and OEM ROM.
- Some apps refuse or behave oddly on secondary displays.
- `adb shell input text` is weaker than ADB Keyboard for Chinese and rich text, but it avoids
  switching the user's global IME. For Chinese-heavy demos, prefer a task flow with selectable
  options or a controlled WebView bridge.
