"""Command line entrypoint for the Wellphone prototype."""

from __future__ import annotations

import argparse
import base64
import importlib.util
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

from .adb import AdbError, adb_available, adb_path, android_home_path, run_adb, run_shell
from .autoglm_runner import OPEN_AUTOGLM, run_task
from .companion import companion_status, dump_windows
from .control_panel import run_control_panel
from .notification import notify_result
from .task_server import TaskServerConfig, run_task_server
from .virtual_display_device import (
    VirtualDisplayDeviceFactory,
    create_virtual_display,
    launch_url_on_display,
    list_displays,
    resolve_display_id,
    enable_soft_keyboard_with_hardware,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="wellphone")
    parser.add_argument("--device-id", default=None, help="ADB serial/device id")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("doctor", help="Check local dependencies and Android shell capabilities")
    sub.add_parser("displays", help="List Android displays")
    sub.add_parser("companion-status", help="Check Wellphone Android companion installation/accessibility status")
    sub.add_parser("companion-dump", help="Print windows visible to the Wellphone accessibility companion")
    sub.add_parser("enable-soft-keyboard", help="Show the emulator soft keyboard even when a hardware keyboard is present")

    create = sub.add_parser("create-display", help="Create an Android shell virtual display")
    create.add_argument("--name", default="wellphone")
    create.add_argument("--width", type=int, default=1080)
    create.add_argument("--height", type=int, default=1920)
    create.add_argument("--density", type=int, default=420)

    scrcpy_display = sub.add_parser("start-scrcpy-display", help="Start a scrcpy-backed virtual display")
    scrcpy_display.add_argument("--width", type=int, default=1080)
    scrcpy_display.add_argument("--height", type=int, default=1920)
    scrcpy_display.add_argument("--density", type=int, default=420)
    scrcpy_display.add_argument("--record", default="/tmp/wellphone_scrcpy_display.mkv")
    scrcpy_display.add_argument("--window-title", default="Wellphone Agent Display")
    scrcpy_display.add_argument("--no-window", action="store_true")
    scrcpy_display.add_argument("--always-on-top", action="store_true")
    scrcpy_display.add_argument("--show-touches", action="store_true")
    scrcpy_display.add_argument(
        "--mouse-mode",
        choices=["sdk", "uhid", "disabled"],
        default="sdk",
        help="scrcpy mouse injection mode. sdk works best for normal clickable windows.",
    )
    scrcpy_display.add_argument(
        "--keyboard-mode",
        choices=["sdk", "uhid", "disabled"],
        default="disabled",
        help="scrcpy keyboard injection mode. disabled isolates the user's keyboard from the agent display.",
    )
    scrcpy_display.add_argument(
        "--display-ime-policy",
        choices=["local", "fallback", "hide"],
        default="local",
        help="local keeps IME policy scoped to the scrcpy display; hide may collapse the phone's current IME on some ROMs.",
    )

    launch = sub.add_parser("launch", help="Launch a package on a display")
    launch.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    launch.add_argument("--package", required=True)

    launch_url = sub.add_parser("launch-url", help="Open a URL on a display")
    launch_url.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    launch_url.add_argument("--url", required=True)

    snapshot = sub.add_parser("snapshot", help="Capture the current contents of a display")
    snapshot.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    snapshot.add_argument("--output", required=True)
    snapshot.add_argument("--scrcpy-snapshot", action="store_true", help="Capture via a short scrcpy recording")
    snapshot.add_argument("--scrcpy-snapshot-seconds", type=float, default=1.0)

    tap_test = sub.add_parser("tap-test", help="Send one display-scoped tap using the agent input path")
    tap_test.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    tap_test.add_argument("--x", type=int, required=True)
    tap_test.add_argument("--y", type=int, required=True)
    tap_test.add_argument("--pointer-source", choices=["touchscreen", "mouse"], default="touchscreen")

    launch_test = sub.add_parser("launch-test", help="Launch an app and print the resulting virtual-display app")
    launch_test.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    launch_test.add_argument("--app", required=True)

    run = sub.add_parser("run", help="Run AutoGLM against a virtual display")
    run.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    run.add_argument("--task", required=True)
    run.add_argument("--base-url", default=None)
    run.add_argument("--model", default=None)
    run.add_argument("--api-key", default=None)
    run.add_argument("--scrcpy-record", default=None, help="Read screenshots from this scrcpy .mkv if screencap fails")
    run.add_argument("--scrcpy-snapshot", action="store_true", help="Fallback to short scrcpy recordings for screenshots")
    run.add_argument("--scrcpy-snapshot-seconds", type=float, default=1.0)
    run.add_argument("--pointer-source", choices=["touchscreen", "mouse"], default="touchscreen")
    run.add_argument(
        "--text-input-mode",
        choices=["companion", "auto", "adb", "ime"],
        default="companion",
        help="Text injection route. companion avoids Android IME; adb is the old fallback.",
    )
    run.add_argument("--max-steps", type=int, default=40)
    run.add_argument("--lang", choices=["cn", "en"], default="cn")
    run.add_argument("--no-notify", action="store_true", help="Do not show a desktop notification when the task finishes")
    run.add_argument("--foreground-notify", action="store_true", help="Open Android notification shade after posting the result")
    run.add_argument(
        "--allow-phone-keyboard",
        dest="keyboard_guard",
        action="store_false",
        help="Keep Android soft keyboard/IME open instead of enforcing virtual-display IME cleanup",
    )
    run.add_argument(
        "--guard-virtual-keyboard",
        dest="keyboard_guard",
        action="store_true",
        help="Close an IME only when Wellphone detects it belongs to the virtual display",
    )
    run.set_defaults(keyboard_guard=False)

    run_with_scrcpy = sub.add_parser("run-with-scrcpy", help="Start scrcpy, keep it alive, and run AutoGLM on its display")
    run_with_scrcpy.add_argument("--width", type=int, default=1080)
    run_with_scrcpy.add_argument("--height", type=int, default=1920)
    run_with_scrcpy.add_argument("--density", type=int, default=420)
    run_with_scrcpy.add_argument("--record", default="/tmp/wellphone_scrcpy_display.mkv")
    run_with_scrcpy.add_argument("--window-title", default="Wellphone Agent Display")
    run_with_scrcpy.add_argument("--always-on-top", action="store_true")
    run_with_scrcpy.add_argument("--show-touches", action="store_true")
    run_with_scrcpy.add_argument("--mouse-mode", choices=["sdk", "uhid", "disabled"], default="sdk")
    run_with_scrcpy.add_argument("--keyboard-mode", choices=["sdk", "uhid", "disabled"], default="disabled")
    run_with_scrcpy.add_argument("--display-ime-policy", choices=["local", "fallback", "hide"], default="local")
    run_with_scrcpy.add_argument("--task", required=True)
    run_with_scrcpy.add_argument("--base-url", default=None)
    run_with_scrcpy.add_argument("--model", default=None)
    run_with_scrcpy.add_argument("--api-key", default=None)
    run_with_scrcpy.add_argument("--scrcpy-snapshot-seconds", type=float, default=1.0)
    run_with_scrcpy.add_argument("--pointer-source", choices=["touchscreen", "mouse"], default="touchscreen")
    run_with_scrcpy.add_argument(
        "--text-input-mode",
        choices=["companion", "auto", "adb", "ime"],
        default="companion",
        help="Text injection route. companion avoids Android IME; adb is the old fallback.",
    )
    run_with_scrcpy.add_argument("--max-steps", type=int, default=40)
    run_with_scrcpy.add_argument("--lang", choices=["cn", "en"], default="cn")
    run_with_scrcpy.add_argument("--no-notify", action="store_true")
    run_with_scrcpy.add_argument(
        "--allow-phone-keyboard",
        dest="keyboard_guard",
        action="store_false",
        help="Keep Android soft keyboard/IME open instead of enforcing virtual-display IME cleanup",
    )
    run_with_scrcpy.add_argument(
        "--guard-virtual-keyboard",
        dest="keyboard_guard",
        action="store_true",
        help="Close an IME only when Wellphone detects it belongs to the virtual display",
    )
    run_with_scrcpy.set_defaults(keyboard_guard=False)
    run_with_scrcpy.add_argument(
        "--foreground-notify",
        action="store_true",
        help="Open Android notification shade after posting the result",
    )
    run_with_scrcpy.add_argument(
        "--close-scrcpy-on-finish",
        action="store_true",
        help="Restore the old behavior and close scrcpy when the task finishes",
    )

    notify_test = sub.add_parser("notify-test", help="Show a test completion notification")
    notify_test.add_argument("--message", default="Wellphone 通知链路已就绪")
    notify_test.add_argument("--foreground-notify", action="store_true", help="Open Android notification shade")

    task_server = sub.add_parser("serve-tasks", help="Receive tasks from the Android companion and run them on an executor device")
    task_server.add_argument("--host", default="127.0.0.1")
    task_server.add_argument("--port", type=int, default=8766)
    task_server.add_argument("--executor-device-id", default="emulator-5554")
    task_server.add_argument("--phone-device-id", default=None, help="Physical phone serial used by takeover mode")
    task_server.add_argument(
        "--phone-display-id",
        default="auto",
        help="Physical phone virtual display id, or 'auto' for the current scrcpy virtual display",
    )
    task_server.add_argument(
        "--phone-scrcpy-snapshot-seconds",
        type=float,
        default=1.0,
        help="Short scrcpy recording duration used for phone virtual-display screenshots",
    )
    task_server.add_argument("--display-id", type=int, default=0)
    task_server.add_argument("--base-url", default=None)
    task_server.add_argument("--model", default=None)
    task_server.add_argument("--api-key", default=None)
    task_server.add_argument("--max-steps", type=int, default=40)
    task_server.add_argument("--lang", choices=["cn", "en"], default="cn")
    task_server.add_argument(
        "--text-input-mode",
        choices=["companion", "auto", "adb", "ime"],
        default="ime",
        help="Text input route. ime is recommended for the isolated emulator executor.",
    )
    task_server.add_argument("--pointer-source", choices=["touchscreen", "mouse"], default="touchscreen")
    task_server.add_argument(
        "--allow-emulator-keyboard",
        dest="keyboard_guard",
        action="store_false",
        help="Let the isolated emulator keep and show its own soft keyboard.",
    )
    task_server.add_argument(
        "--guard-virtual-keyboard",
        dest="keyboard_guard",
        action="store_true",
        help="Close an IME only when Wellphone detects it belongs to the executor display.",
    )
    task_server.set_defaults(keyboard_guard=False)

    bridge = sub.add_parser("setup-phone-bridge", help="Map the phone's localhost port to the Mac task server with adb reverse")
    bridge.add_argument("--phone-device-id", default=None)
    bridge.add_argument("--port", type=int, default=8766)

    type_test = sub.add_parser("type-test", help="Inject text on the virtual display without switching IME")
    type_test.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    type_test.add_argument("--text", required=True)
    type_test.add_argument(
        "--text-input-mode",
        choices=["companion", "auto", "adb", "ime"],
        default="companion",
        help="Text injection route. companion avoids Android IME; adb is the old fallback.",
    )

    fill_text = sub.add_parser("fill-text", help="Direct-fill text into the current virtual-display editable field")
    fill_text.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    fill_text.add_argument("--text", required=True)
    fill_text.add_argument(
        "--text-input-mode",
        choices=["companion", "auto", "adb", "ime"],
        default="companion",
        help="Text injection route. companion avoids Android IME; adb is the old fallback.",
    )

    control_panel = sub.add_parser("control-panel", help="Open a local web control panel for the virtual display")
    control_panel.add_argument("--display-id", default="auto", help="Display id or 'auto' for the scrcpy virtual display")
    control_panel.add_argument("--host", default="127.0.0.1")
    control_panel.add_argument("--port", type=int, default=8765)
    control_panel.add_argument("--scrcpy-snapshot-seconds", type=float, default=1.0)

    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return doctor(args.device_id)
        if args.command == "displays":
            print(list_displays(args.device_id))
            return 0
        if args.command == "companion-status":
            print_companion_statuses(companion_status(args.device_id))
            return 0
        if args.command == "companion-dump":
            result = dump_windows(args.device_id)
            print(result.detail)
            return 0 if result.ok else 3
        if args.command == "enable-soft-keyboard":
            enable_soft_keyboard_with_hardware(args.device_id)
            print("Enabled soft keyboard while hardware keyboard is present.")
            return 0
        if args.command == "create-display":
            print(create_virtual_display(args.name, args.width, args.height, args.density, device_id=args.device_id))
            return 0
        if args.command == "start-scrcpy-display":
            return start_scrcpy_display(args)
        if args.command == "launch":
            display_id = resolve_display_id(args.display_id, args.device_id)
            run_shell(
                [
                    "am",
                    "start",
                    "--display",
                    str(display_id),
                    "-a",
                    "android.intent.action.MAIN",
                    "-c",
                    "android.intent.category.LAUNCHER",
                    "-p",
                    args.package,
                ],
                device_id=args.device_id,
            )
            return 0
        if args.command == "launch-url":
            display_id = resolve_display_id(args.display_id, args.device_id)
            launch_url_on_display(args.url, display_id, args.device_id)
            return 0
        if args.command == "snapshot":
            display_id = resolve_display_id(args.display_id, args.device_id)
            factory = VirtualDisplayDeviceFactory(
                display_id,
                device_id=args.device_id,
                scrcpy_snapshot=args.scrcpy_snapshot,
                scrcpy_snapshot_seconds=args.scrcpy_snapshot_seconds,
            )
            if args.scrcpy_snapshot:
                shot = factory.get_scrcpy_snapshot_screenshot(output_path=args.output)
            else:
                shot = factory._get_adb_screenshot(timeout=10)
                Path(args.output).parent.mkdir(parents=True, exist_ok=True)
                Path(args.output).write_bytes(base64.b64decode(shot.base64_data))
            print(f"Wrote {args.output} ({shot.width}x{shot.height})")
            return 0
        if args.command == "tap-test":
            display_id = resolve_display_id(args.display_id, args.device_id)
            factory = VirtualDisplayDeviceFactory(
                display_id,
                device_id=args.device_id,
                pointer_source=args.pointer_source,
            )
            factory.tap(args.x, args.y, args.device_id)
            print(f"Tapped display {display_id} at {args.x},{args.y} via {args.pointer_source}")
            return 0
        if args.command == "launch-test":
            display_id = resolve_display_id(args.display_id, args.device_id)
            factory = VirtualDisplayDeviceFactory(display_id, device_id=args.device_id)
            ok = factory.launch_app(args.app, args.device_id)
            print(f"Launch {args.app!r} on display {display_id}: {'OK' if ok else 'MISS'}")
            print(f"Current app: {factory.get_current_app(args.device_id)}")
            return 0 if ok else 3
        if args.command == "run":
            display_id = resolve_display_id(args.display_id, args.device_id)
            result = run_task(
                args.task,
                display_id=display_id,
                device_id=args.device_id,
                base_url=args.base_url,
                model=args.model,
                api_key=args.api_key,
                screenshot_record_path=args.scrcpy_record,
                scrcpy_snapshot=args.scrcpy_snapshot,
                scrcpy_snapshot_seconds=args.scrcpy_snapshot_seconds,
                keyboard_guard=args.keyboard_guard,
                text_input_mode=args.text_input_mode,
                pointer_source=args.pointer_source,
                max_steps=args.max_steps,
                lang=args.lang,
            )
            print(result)
            if not args.no_notify:
                print_notify_statuses(
                    notify_result(result, device_id=args.device_id, foreground_android=args.foreground_notify)
                )
            return 0
        if args.command == "run-with-scrcpy":
            return run_with_scrcpy_display(args)
        if args.command == "notify-test":
            print_notify_statuses(
                notify_result(
                    args.message,
                    subtitle="测试通知",
                    device_id=args.device_id,
                    foreground_android=args.foreground_notify,
                )
            )
            return 0
        if args.command == "serve-tasks":
            run_task_server(
                host=args.host,
                port=args.port,
                config=TaskServerConfig(
                    executor_device_id=args.executor_device_id,
                    phone_device_id=args.phone_device_id,
                    phone_display_id=args.phone_display_id,
                    phone_scrcpy_snapshot_seconds=args.phone_scrcpy_snapshot_seconds,
                    display_id=args.display_id,
                    base_url=args.base_url,
                    model=args.model,
                    api_key=args.api_key,
                    max_steps=args.max_steps,
                    lang=args.lang,
                    text_input_mode=args.text_input_mode,
                    pointer_source=args.pointer_source,
                    keyboard_guard=args.keyboard_guard,
                ),
            )
            return 0
        if args.command == "setup-phone-bridge":
            phone_device_id = args.phone_device_id or first_connected_phone()
            if not phone_device_id:
                raise AdbError("No physical Android phone found. Connect the phone with USB debugging enabled.")
            run_adb(
                ["reverse", f"tcp:{args.port}", f"tcp:{args.port}"],
                device_id=phone_device_id,
                timeout=10,
            )
            print(f"Mapped {phone_device_id}:127.0.0.1:{args.port} -> Mac 127.0.0.1:{args.port}")
            return 0
        if args.command in {"type-test", "fill-text"}:
            display_id = resolve_display_id(args.display_id, args.device_id)
            factory = VirtualDisplayDeviceFactory(display_id, device_id=args.device_id, text_input_mode=args.text_input_mode)
            factory.type_text(args.text, args.device_id)
            print(f"Filled safely on display {display_id}: {args.text}")
            return 0
        if args.command == "control-panel":
            run_control_panel(
                host=args.host,
                port=args.port,
                display_id=args.display_id,
                device_id=args.device_id,
                scrcpy_snapshot_seconds=args.scrcpy_snapshot_seconds,
            )
            return 0
    except AdbError as exc:
        print(f"ADB error: {exc}", file=sys.stderr)
        return 2

    return 1


def start_scrcpy_display(args: argparse.Namespace) -> int:
    cmd = build_scrcpy_display_cmd(args)
    env = scrcpy_env()
    print("Starting scrcpy. Keep this process running; the virtual display is destroyed on exit.", flush=True)
    print(f"Recording frames to: {args.record}", flush=True)
    print("Look for a log line like: New display: ... (id=2)", flush=True)
    print(
        "scrcpy controls: left click=tap, right click=Back, middle click=Home, Alt/Command+b=Back, Alt/Command+h=Home.",
        flush=True,
    )
    if args.keyboard_mode == "disabled":
        print("Keyboard isolation is on: scrcpy will not forward your host keyboard to Android.", flush=True)
    return subprocess.call(cmd, env=env)


def run_with_scrcpy_display(args: argparse.Namespace) -> int:
    cmd = build_scrcpy_display_cmd(args)
    env = scrcpy_env()
    print("Starting scrcpy and waiting for the virtual display id...", flush=True)
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
    )
    display_id = None
    assert proc.stdout is not None
    for line in proc.stdout:
        print(line, end="")
        match = re.search(r"New display: .*\(id=(\d+)\)", line)
        if match:
            display_id = int(match.group(1))
            break
        if proc.poll() is not None:
            break
    if display_id is None:
        proc.terminate()
        raise AdbError("scrcpy did not create a virtual display. Check the scrcpy output above.")

    threading.Thread(target=drain_process_output, args=(proc,), daemon=True).start()
    print(f"Running AutoGLM on scrcpy display {display_id}", flush=True)
    if args.keyboard_mode == "disabled":
        print("Keyboard isolation is on: scrcpy mouse remains active, host keyboard forwarding is disabled.", flush=True)
    try:
        result = run_task(
            args.task,
            display_id=display_id,
            device_id=args.device_id,
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
            screenshot_record_path=None,
            scrcpy_snapshot=True,
            scrcpy_snapshot_seconds=args.scrcpy_snapshot_seconds,
            keyboard_guard=args.keyboard_guard,
            text_input_mode=args.text_input_mode,
            pointer_source=args.pointer_source,
            max_steps=args.max_steps,
            lang=args.lang,
        )
        print(result)
        if not args.no_notify:
            print_notify_statuses(
                notify_result(result, device_id=args.device_id, foreground_android=args.foreground_notify)
            )
        if not args.close_scrcpy_on_finish:
            print("AutoGLM finished. scrcpy is still running; close its window or press Ctrl+C to end the display.", flush=True)
            try:
                return proc.wait()
            except KeyboardInterrupt:
                print("Stopping scrcpy...", flush=True)
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                return 130
        return 0
    finally:
        if args.close_scrcpy_on_finish and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()


def drain_process_output(proc: subprocess.Popen) -> None:
    if proc.stdout is None:
        return
    for line in proc.stdout:
        print(line, end="")


def build_scrcpy_display_cmd(args: argparse.Namespace) -> list[str]:
    adb = adb_path()
    if not adb:
        raise AdbError("adb is required to start scrcpy")

    cmd = [
        "scrcpy",
        f"--new-display={args.width}x{args.height}/{args.density}",
        "--no-audio",
        f"--mouse={args.mouse_mode}",
        f"--keyboard={args.keyboard_mode}",
        "--mouse-bind=bhsn:++++",
        "--shortcut-mod=lalt,lsuper",
        f"--display-ime-policy={args.display_ime_policy}",
        f"--record={args.record}",
        "--window-title",
        args.window_title,
    ]
    if args.always_on_top:
        cmd.append("--always-on-top")
    if args.show_touches:
        cmd.append("--show-touches")
    if getattr(args, "no_window", False):
        cmd.append("--no-window")
    if getattr(args, "device_id", None):
        cmd.extend(["--serial", args.device_id])
    return cmd


def scrcpy_env() -> dict[str, str]:
    env = os.environ.copy()
    env["ADB"] = adb_path() or "adb"
    env["HOME"] = android_home_path()
    return env


def print_notify_statuses(statuses) -> None:
    for status in statuses:
        prefix = "OK" if status.ok else "MISS"
        print(f"{prefix:4} notify {status.channel:<8} {status.detail}")


def print_companion_statuses(statuses) -> None:
    labels = ["installed", "accessibility", "service"]
    for label, status in zip(labels, statuses):
        prefix = "OK" if status.ok else "MISS"
        print(f"{prefix:4} companion {label:<13} {status.detail}")


def doctor(device_id: str | None = None) -> int:
    checks: list[tuple[str, bool, str]] = []
    checks.append(("python", True, sys.executable))
    checks.append(("adb available", adb_available(), adb_path() or "not found"))
    checks.append(("Open-AutoGLM source", OPEN_AUTOGLM.exists(), str(OPEN_AUTOGLM)))
    checks.append(("Pillow", importlib.util.find_spec("PIL") is not None, "required for screenshots"))
    checks.append(("openai", importlib.util.find_spec("openai") is not None, "required for AutoGLM API"))
    checks.append(("scrcpy", shutil_which("scrcpy") is not None, shutil_which("scrcpy") or "required for scrcpy virtual display"))

    if adb_available():
        devices = run_adb(["devices", "-l"], device_id=None, check=False).output
        connected = parse_adb_devices(devices, status="device")
        unauthorized = parse_adb_devices(devices, status="unauthorized")
        offline = parse_adb_devices(devices, status="offline")
        checks.append(("adb devices", len(connected) > 0, devices or "no devices"))
        statuses = companion_status(device_id)
        checks.append(
            (
                "Wellphone companion",
                all(status.ok for status in statuses),
                " | ".join(status.detail for status in statuses),
            )
        )
        if not connected:
            if unauthorized:
                print("Android device is visible but unauthorized. Unlock the phone and accept the RSA debugging prompt.")
            elif offline:
                print("Android device is visible but offline. Reconnect USB and restart adb server.")
            else:
                print("No Android device is visible to adb. Check USB mode, cable, port, and developer settings.")
            return print_checks(checks)
        shell_checks = [
            ("am available", ["am", "start"]),
            ("input display flag", ["input"]),
            ("screencap display flag", ["screencap", "-h"]),
            ("cmd display", ["cmd", "display", "help"]),
        ]
        for label, cmd in shell_checks:
            result = run_shell(cmd, device_id=device_id, check=False)
            text = result.output
            if label == "am available":
                ok = "Error" in text or "Exception" in text or result.returncode != 127
            elif label == "input display flag":
                ok = "-d" in text or "display" in text.lower()
            elif label == "screencap display flag":
                ok = "-d" in text or "display" in text.lower()
            else:
                ok = "Display manager commands" in text or result.returncode == 0
            checks.append((label, ok, one_line(text)))

    return print_checks(checks)


def print_checks(checks: list[tuple[str, bool, str]]) -> int:
    width = max(len(name) for name, _, _ in checks)
    failed = False
    for name, ok, detail in checks:
        failed = failed or not ok
        status = "OK" if ok else "MISS"
        print(f"{status:4} {name:<{width}} {detail}")
    return 1 if failed else 0


def parse_adb_devices(output: str, *, status: str) -> list[str]:
    devices: list[str] = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.startswith("List of devices"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[1] == status:
            devices.append(parts[0])
    return devices


def first_connected_phone() -> str | None:
    devices = run_adb(["devices"], device_id=None, check=False).output
    for device_id in parse_adb_devices(devices, status="device"):
        if not device_id.startswith("emulator-"):
            return device_id
    return None


def one_line(text: str, limit: int = 160) -> str:
    value = " ".join(text.split())
    if len(value) > limit:
        return value[: limit - 3] + "..."
    return value


def shutil_which(command: str) -> str | None:
    import shutil

    return shutil.which(command)


if __name__ == "__main__":
    raise SystemExit(main())
