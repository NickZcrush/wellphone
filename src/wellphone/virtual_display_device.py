"""Open-AutoGLM-compatible device backend scoped to an Android display id."""

from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from urllib.parse import quote_plus

from PIL import Image

from .adb import AdbError, adb_path, android_home_path, run_adb, run_shell
from .companion import probe_editable_on_display, set_text_on_display


@dataclass
class Screenshot:
    base64_data: str
    width: int
    height: int
    is_sensitive: bool = False


@dataclass(frozen=True)
class ImeState:
    visible: bool
    display_id: int | None


class VirtualDisplayDeviceFactory:
    """DeviceFactory duck type used by Open-AutoGLM's PhoneAgent.

    The upstream factory sends all input to Android's foreground display. This class keeps the same
    method names but scopes launch, screenshot, and input commands to ``display_id`` where Android
    exposes display-aware shell commands.
    """

    device_type = "wellphone-virtual-display"
    browser_packages = {
        "com.android.chrome",
        "org.chromium.chrome",
        "com.quark.browser",
        "com.UCMobile",
        "com.baidu.searchbox",
        "com.tencent.mtt",
    }

    def __init__(
        self,
        display_id: int,
        *,
        device_id: str | None = None,
        screenshot_record_path: str | None = None,
        scrcpy_snapshot: bool = False,
        scrcpy_snapshot_seconds: float = 1.0,
        keyboard_guard: bool = True,
        text_input_mode: str = "companion",
        pointer_source: str = "touchscreen",
        ffmpeg_path: str | None = None,
        launch_delay: float = 2.0,
        action_delay: float = 0.8,
    ) -> None:
        self.display_id = int(display_id)
        self.device_id = device_id
        self.screenshot_record_path = screenshot_record_path
        self.scrcpy_snapshot = scrcpy_snapshot
        self.scrcpy_snapshot_seconds = scrcpy_snapshot_seconds
        self.keyboard_guard = keyboard_guard
        self.text_input_mode = text_input_mode
        self.pointer_source = pointer_source
        self.ffmpeg_path = ffmpeg_path or shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
        self.launch_delay = launch_delay
        self.action_delay = action_delay
        self.last_tap: tuple[int, int] | None = None

    def get_screenshot(self, device_id: str | None = None, timeout: int = 10) -> Screenshot:
        try:
            return self._get_adb_screenshot(device_id, timeout)
        except Exception:
            if self.scrcpy_snapshot:
                return self.get_scrcpy_snapshot_screenshot(device_id=device_id, timeout=timeout)
            if self.screenshot_record_path:
                return self._get_record_screenshot(timeout)
            raise

    def _get_adb_screenshot(self, device_id: str | None = None, timeout: int = 10) -> Screenshot:
        target = device_id or self.device_id
        local_path = Path(tempfile.gettempdir()) / f"wellphone_display_{self.display_id}.png"
        remote_path = f"/sdcard/wellphone_display_{self.display_id}.png"

        # Most modern builds support screencap -d. Some emulator images reject -d 0 even
        # though plain screencap works for the default display.
        result = run_shell(
            ["screencap", "-d", str(self.display_id), "-p", remote_path],
            device_id=target,
            timeout=timeout,
            check=False,
        )
        if result.returncode != 0 and self.display_id == 0:
            result = run_shell(
                ["screencap", "-p", remote_path],
                device_id=target,
                timeout=timeout,
                check=False,
            )
        if result.returncode != 0:
            raise AdbError(f"display-scoped screencap failed: {result.output}")

        run_adb(["pull", remote_path, str(local_path)], device_id=target, timeout=timeout)
        if not local_path.exists() or local_path.stat().st_size == 0:
            raise AdbError(f"display-scoped screencap produced an empty file for display {self.display_id}")
        return _encode_png(local_path)

    def _get_record_screenshot(self, timeout: int = 10) -> Screenshot:
        if not self.screenshot_record_path:
            raise AdbError("No scrcpy record path configured for screenshot fallback")

        record_path = Path(self.screenshot_record_path)
        if not record_path.exists() or record_path.stat().st_size == 0:
            raise AdbError(f"scrcpy record file is not ready: {record_path}")

        local_path = Path(tempfile.gettempdir()) / f"wellphone_record_{self.display_id}.png"
        self._extract_latest_record_frame(record_path, local_path, timeout)
        return _encode_png(local_path)

    def get_scrcpy_snapshot_screenshot(
        self,
        *,
        device_id: str | None = None,
        timeout: int = 15,
        output_path: str | None = None,
    ) -> Screenshot:
        target = device_id or self.device_id
        scrcpy_path = shutil.which("scrcpy")
        adb = adb_path()
        if not scrcpy_path:
            raise AdbError("scrcpy not found. Install scrcpy 4.1+ to capture scrcpy virtual displays.")
        if not adb:
            raise AdbError("adb not found. Install Android platform-tools or set PATH/ADB.")

        stamp = int(time.time() * 1000)
        record_path = Path(tempfile.gettempdir()) / f"wellphone_snapshot_{self.display_id}_{stamp}.mkv"
        local_path = Path(output_path) if output_path else Path(tempfile.gettempdir()) / f"wellphone_snapshot_{self.display_id}_{stamp}.png"
        local_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            scrcpy_path,
            f"--display-id={self.display_id}",
            "--no-window",
            "--no-audio",
            f"--record={record_path}",
            f"--time-limit={self.scrcpy_snapshot_seconds:g}",
        ]
        if target:
            cmd.extend(["--serial", target])

        env = os.environ.copy()
        env["ADB"] = adb
        env["HOME"] = android_home_path()
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=max(timeout, int(self.scrcpy_snapshot_seconds) + 8),
            env=env,
        )
        if proc.returncode != 0:
            raise AdbError(f"scrcpy snapshot failed: {(proc.stdout + proc.stderr).strip()}")
        if not record_path.exists() or record_path.stat().st_size == 0:
            raise AdbError(f"scrcpy snapshot produced an empty recording: {record_path}")

        try:
            self._extract_latest_record_frame(record_path, local_path, timeout)
            return _encode_png(local_path, cleanup=output_path is None)
        finally:
            try:
                record_path.unlink()
            except OSError:
                pass

    def _extract_latest_record_frame(self, record_path: Path, local_path: Path, timeout: int = 10) -> None:
        try:
            proc = subprocess.run(
                [
                    self.ffmpeg_path,
                    "-y",
                    "-sseof",
                    "-1",
                    "-i",
                    str(record_path),
                    "-frames:v",
                    "1",
                    "-update",
                    "1",
                    str(local_path),
                ],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except FileNotFoundError as exc:
            raise AdbError(f"ffmpeg not found at {self.ffmpeg_path}. Install ffmpeg or set PATH.") from exc
        if proc.returncode != 0:
            raise AdbError(f"ffmpeg failed to extract scrcpy frame: {proc.stderr.strip()}")
        if not local_path.exists() or local_path.stat().st_size == 0:
            raise AdbError(f"ffmpeg produced an empty screenshot: {local_path}")

    def get_current_app(self, device_id: str | None = None) -> str:
        target = device_id or self.device_id
        output = run_shell(["dumpsys", "activity", "activities"], device_id=target, timeout=10).output
        display_block = _extract_display_block(output, self.display_id)
        match = re.search(r"([a-zA-Z0-9_.]+)/([a-zA-Z0-9_.$]+)", display_block)
        if match:
            return match.group(1)
        return f"Virtual Display {self.display_id}"

    def tap(self, x: int, y: int, device_id: str | None = None, delay: float | None = None) -> None:
        self.last_tap = (x, y)
        if self._should_skip_editable_tap(x, y, device_id):
            time.sleep(delay if delay is not None else 0.1)
            return
        self._pointer_input(["tap", str(x), str(y)], device_id, delay)
        self.dismiss_soft_keyboard(device_id)

    def double_tap(self, x: int, y: int, device_id: str | None = None, delay: float | None = None) -> None:
        self.tap(x, y, device_id, 0.1)
        self.tap(x, y, device_id, delay)

    def long_press(
        self,
        x: int,
        y: int,
        duration_ms: int = 1200,
        device_id: str | None = None,
        delay: float | None = None,
    ) -> None:
        self._pointer_input(["swipe", str(x), str(y), str(x), str(y), str(duration_ms)], device_id, delay)

    def swipe(
        self,
        start_x: int,
        start_y: int,
        end_x: int,
        end_y: int,
        duration_ms: int | None = None,
        device_id: str | None = None,
        delay: float | None = None,
    ) -> None:
        duration = str(duration_ms or 700)
        self._pointer_input(
            ["swipe", str(start_x), str(start_y), str(end_x), str(end_y), duration],
            device_id,
            delay,
        )

    def back(self, device_id: str | None = None, delay: float | None = None) -> None:
        self._input(["keyevent", "KEYCODE_BACK"], device_id, delay)

    def home(self, device_id: str | None = None, delay: float | None = None) -> None:
        self._input(["keyevent", "KEYCODE_HOME"], device_id, delay)

    def keyevent(self, keycode: str, device_id: str | None = None, delay: float | None = None) -> None:
        self._input(["keyevent", keycode], device_id, delay)

    def launch_app(self, app_name: str, device_id: str | None = None, delay: float | None = None) -> bool:
        # AutoGLM passes logical app names. Reuse upstream mapping when present.
        from phone_agent.config.apps import APP_PACKAGES

        package = APP_PACKAGES.get(app_name, app_name)
        target = device_id or self.device_id
        component = _resolve_launcher_component(package, target)
        if component:
            result = run_shell(
                [
                    "am",
                    "start",
                    "--display",
                    str(self.display_id),
                    "-f",
                    "0x18000000",
                    "-n",
                    component,
                    "-a",
                    "android.intent.action.MAIN",
                    "-c",
                    "android.intent.category.LAUNCHER",
                ],
                device_id=target,
                timeout=15,
                check=False,
            )
            time.sleep(delay if delay is not None else self.launch_delay)
            if result.returncode == 0 and self._current_app_matches(package, target):
                return True

        result = run_shell(
            [
                "monkey",
                "--display",
                str(self.display_id),
                "-p",
                package,
                "-c",
                "android.intent.category.LAUNCHER",
                "1",
            ],
            device_id=target,
            timeout=15,
            check=False,
        )
        if result.returncode != 0 or "No activities found" in result.output:
            result = run_shell(
                [
                    "am",
                    "start",
                    "--display",
                    str(self.display_id),
                    "-a",
                    "android.intent.action.MAIN",
                    "-c",
                    "android.intent.category.LAUNCHER",
                    "-p",
                    package,
                ],
                device_id=target,
                timeout=15,
                check=False,
            )
        time.sleep(delay if delay is not None else self.launch_delay)
        return result.returncode == 0 and self._current_app_matches(package, target)

    def type_text(self, text: str, device_id: str | None = None) -> None:
        target_device = device_id or self.device_id
        if not display_exists(self.display_id, target_device):
            raise AdbError(
                f"Display {self.display_id} is not visible to adb. scrcpy virtual display ids change "
                "every launch; start scrcpy and use --display-id auto, or pass the current id."
            )

        # Companion/auto modes avoid Android IME because it is global on physical phones.
        if self.text_input_mode in {"companion", "auto"}:
            x, y = self.last_tap if self.last_tap else (None, None)
            companion = set_text_on_display(
                text,
                display_id=self.display_id,
                x=x,
                y=y,
                device_id=target_device,
            )
            if companion.ok:
                time.sleep(self.action_delay)
                return
            if self.text_input_mode == "companion":
                raise AdbError(
                    "Wellphone companion text injection failed. Install the companion app and enable "
                    f"its accessibility service. Detail: {companion.detail}"
                )

        if self.text_input_mode == "ime" and _current_ime_is_adb_keyboard(target_device):
            encoded = base64.b64encode(text.encode("utf-8")).decode("utf-8")
            result = run_shell(
                ["am", "broadcast", "-a", "ADB_INPUT_B64", "--es", "msg", encoded],
                device_id=target_device,
                timeout=10,
                check=False,
            )
            if result.returncode != 0:
                raise AdbError(f"ADB Keyboard text broadcast failed: {result.output}")
            time.sleep(self.action_delay)
            return

        if not _is_adb_input_text_safe(text) and self._try_browser_search_intent(text, device_id):
            return
        if not _is_adb_input_text_safe(text):
            if self.text_input_mode == "ime":
                raise AdbError(
                    "Non-ASCII text input needs a browser search intent or an emulator-safe input method. "
                    "Wellphone did not use clipboard paste because it can leak the user's existing clipboard."
                )
            raise AdbError(
                "Non-ASCII text input outside the browser requires the Android system IME on this device. "
                "Wellphone blocked it so the user can keep typing on the physical screen."
            )
        escaped = _escape_input_text(text)
        self._input(["text", escaped], device_id, self.action_delay)

    def clear_text(self, device_id: str | None = None) -> None:
        if self.text_input_mode == "companion":
            return
        target = device_id or self.device_id
        if self.text_input_mode == "ime" and _current_ime_is_adb_keyboard(target):
            result = run_shell(
                ["am", "broadcast", "-a", "ADB_CLEAR_TEXT"],
                device_id=target,
                timeout=10,
                check=False,
            )
            if result.returncode == 0:
                time.sleep(0.1)
                return
        # Select all + delete using display-scoped key events where supported.
        if not self._keycombination(["KEYCODE_CTRL_LEFT", "KEYCODE_A"], device_id, 0.1):
            self._input(["keyevent", "--longpress", "KEYCODE_MOVE_END"], device_id, 0.1)
        self._input(["keyevent", "KEYCODE_DEL"], device_id, 0.1)

    def detect_and_set_adb_keyboard(self, device_id: str | None = None) -> str:
        # Upstream calls this before Type. Returning a sentinel keeps Type flow intact without
        # switching the user's physical keyboard.
        if self.text_input_mode == "ime":
            target = device_id or self.device_id
            current = run_shell(
                ["settings", "get", "secure", "default_input_method"],
                device_id=target,
                timeout=10,
                check=False,
            ).output.strip()
            ime_list = run_shell(
                ["ime", "list", "-s"],
                device_id=target,
                timeout=10,
                check=False,
            ).output
            adb_ime = "com.android.adbkeyboard/.AdbIME"
            if adb_ime not in ime_list:
                if _is_emulator_device(target):
                    return current or "wellphone:emulator-native-ime"
                raise AdbError(
                    "ADB Keyboard is not installed/enabled on this device. Install and enable "
                    "com.android.adbkeyboard/.AdbIME, or use --text-input-mode companion."
                )
            if adb_ime not in current:
                result = run_shell(["ime", "set", adb_ime], device_id=target, timeout=10, check=False)
                if result.returncode != 0:
                    raise AdbError(f"failed to switch to ADB Keyboard: {result.output}")
            return current or "wellphone:no-previous-ime"
        return "wellphone:no-ime-switch"

    def restore_keyboard(self, ime: str, device_id: str | None = None) -> None:
        target = device_id or self.device_id
        if (
            self.text_input_mode == "ime"
            and ime
            and not ime.startswith("wellphone:")
        ):
            run_shell(["ime", "set", ime], device_id=target, timeout=10, check=False)
        return None

    def list_devices(self):
        from phone_agent.adb import list_devices

        return list_devices()

    def _input(self, args: list[str], device_id: str | None, delay: float | None) -> None:
        target = device_id or self.device_id
        result = run_shell(
            ["input", "-d", str(self.display_id), *args],
            device_id=target,
            timeout=10,
            check=False,
        )
        if result.returncode != 0:
            raise AdbError(f"display-scoped input failed: {result.output}")
        time.sleep(delay if delay is not None else self.action_delay)

    def _should_skip_editable_tap(self, x: int, y: int, device_id: str | None = None) -> bool:
        if not self.keyboard_guard or self.text_input_mode != "companion":
            return False
        result = probe_editable_on_display(
            display_id=self.display_id,
            x=x,
            y=y,
            device_id=device_id or self.device_id,
        )
        return result.ok

    def _pointer_input(self, args: list[str], device_id: str | None, delay: float | None) -> None:
        target = device_id or self.device_id
        result = run_shell(
            ["input", self.pointer_source, "-d", str(self.display_id), *args],
            device_id=target,
            timeout=10,
            check=False,
        )
        if result.returncode != 0 and self.pointer_source != "touchscreen":
            result = run_shell(
                ["input", "touchscreen", "-d", str(self.display_id), *args],
                device_id=target,
                timeout=10,
                check=False,
            )
        if result.returncode != 0:
            raise AdbError(f"display-scoped pointer input failed: {result.output}")
        time.sleep(delay if delay is not None else self.action_delay)

    def _keycombination(self, keys: list[str], device_id: str | None, delay: float | None) -> bool:
        target = device_id or self.device_id
        result = run_shell(
            ["input", "-d", str(self.display_id), "keycombination", *keys],
            device_id=target,
            timeout=10,
            check=False,
        )
        if result.returncode == 0:
            time.sleep(delay if delay is not None else self.action_delay)
            return True
        return False

    def dismiss_soft_keyboard(self, device_id: str | None = None, *, before_state: ImeState | None = None) -> None:
        if not self.keyboard_guard:
            return
        target = device_id or self.device_id
        current = self._read_ime_state(target)
        if current is None or not current.visible:
            return
        if not self._should_close_ime(current, before_state):
            return
        try:
            run_shell(
                ["input", "-d", str(self.display_id), "keyevent", "KEYCODE_BACK"],
                device_id=target,
                timeout=2,
                check=False,
            )
        except subprocess.TimeoutExpired:
            return
        time.sleep(0.2)

    def _read_ime_state(self, device_id: str | None = None) -> ImeState | None:
        if not self.keyboard_guard:
            return None
        target = device_id or self.device_id
        result = run_shell(["dumpsys", "input_method"], device_id=target, timeout=8, check=False)
        if result.returncode != 0:
            return None
        return ImeState(
            visible=_input_method_visible(result.output),
            display_id=_input_method_display_id(result.output),
        )

    def _should_close_ime(self, current: ImeState, before: ImeState | None) -> bool:
        if current.display_id != self.display_id:
            return False
        if before and before.visible and before.display_id != self.display_id:
            return False
        return True

    def _try_browser_search_intent(self, text: str, device_id: str | None = None) -> bool:
        current_app = self.get_current_app(device_id)
        if current_app not in self.browser_packages:
            return False
        query = quote_plus(text, safe="")
        launch_url_on_display(f"https://www.baidu.com/s?wd={query}", self.display_id, device_id or self.device_id)
        time.sleep(self.launch_delay)
        return True

    def _current_app_matches(self, package: str, device_id: str | None = None) -> bool:
        try:
            current_app = self.get_current_app(device_id)
        except AdbError:
            return False
        return current_app == package or current_app.startswith(package + ".")


def _encode_png(local_path: Path, *, cleanup: bool = True) -> Screenshot:
    img = Image.open(local_path)
    width, height = img.size
    with BytesIO() as buffered:
        img.save(buffered, format="PNG")
        payload = base64.b64encode(buffered.getvalue()).decode("utf-8")
    if cleanup:
        try:
            local_path.unlink()
        except OSError:
            pass
    return Screenshot(payload, width, height, False)


def resolve_display_id(value: str | int, device_id: str | None = None) -> int:
    if isinstance(value, int):
        return value
    if value != "auto":
        try:
            return int(value)
        except ValueError as exc:
            raise AdbError(f"display id must be an integer or 'auto': {value}") from exc

    displays = list_displays(device_id)
    candidates = _scrcpy_display_ids(displays)
    if not candidates:
        raise AdbError("No scrcpy virtual display found. Start one with `wellphone.cli start-scrcpy-display`.")
    return candidates[-1]


def launch_url_on_display(url: str, display_id: int, device_id: str | None = None) -> None:
    generic = run_shell(
        [
            "am",
            "start",
            "--display",
            str(display_id),
            "-f",
            "0x18000000",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            url,
        ],
        device_id=device_id,
        timeout=15,
        check=False,
    )
    if generic.returncode == 0:
        return

    run_shell(
        [
            "am",
            "start",
            "--display",
            str(display_id),
            "-f",
            "0x18000000",
            "-n",
            "com.android.chrome/com.google.android.apps.chrome.Main",
            "-a",
            "android.intent.action.VIEW",
            "-d",
            url,
        ],
        device_id=device_id,
        timeout=15,
        check=True,
    )


def _resolve_launcher_component(package: str, device_id: str | None = None) -> str | None:
    result = run_shell(
        [
            "cmd",
            "package",
            "resolve-activity",
            "--brief",
            "-a",
            "android.intent.action.MAIN",
            "-c",
            "android.intent.category.LAUNCHER",
            "-p",
            package,
        ],
        device_id=device_id,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        return None
    for line in reversed(result.output.splitlines()):
        line = line.strip()
        if "/" not in line or line.startswith("priority="):
            continue
        left, right = line.split("/", 1)
        if left != package:
            continue
        if right.startswith("."):
            right = package + right
        return f"{left}/{right}"
    return None


def create_virtual_display(
    name: str,
    width: int,
    height: int,
    density: int,
    *,
    device_id: str | None = None,
) -> str:
    result = run_shell(
        ["cmd", "display", "create-virtual-display", name, str(width), str(height), str(density)],
        device_id=device_id,
        timeout=15,
        check=False,
    )
    if result.returncode != 0:
        raise AdbError(result.output)
    return result.output


def list_displays(device_id: str | None = None) -> str:
    result = run_shell(["cmd", "display", "get-displays"], device_id=device_id, timeout=10, check=False)
    if result.returncode == 0 and result.output:
        return result.output
    return run_shell(["dumpsys", "display"], device_id=device_id, timeout=10).output


def display_exists(display_id: int, device_id: str | None = None) -> bool:
    return display_id in _display_ids(list_displays(device_id))


def enable_soft_keyboard_with_hardware(device_id: str | None = None) -> None:
    result = run_shell(
        ["settings", "put", "secure", "show_ime_with_hard_keyboard", "1"],
        device_id=device_id,
        timeout=5,
        check=False,
    )
    if result.returncode != 0:
        raise AdbError(f"failed to enable emulator soft keyboard: {result.output}")


def _display_ids(output: str) -> set[int]:
    ids: set[int] = set()
    for line in output.splitlines():
        for match in re.finditer(r"Display id (\d+):|displayId[ =](\d+)|Display #(\d+)", line):
            ids.add(int(next(group for group in match.groups() if group is not None)))
    return ids


def _display_size(output: str, display_id: int) -> tuple[int, int] | None:
    block = _extract_display_block(output, display_id)
    match = re.search(r"real\s+(\d+)\s+x\s+(\d+)", block)
    if match:
        return int(match.group(1)), int(match.group(2))
    match = re.search(r"DisplayMetrics\{[^}]*width=(\d+),\s*height=(\d+)", block)
    if match:
        return int(match.group(1)), int(match.group(2))
    return None


def _scrcpy_display_ids(output: str) -> list[int]:
    ids: list[int] = []
    current_id: int | None = None
    current_block: list[str] = []

    def flush() -> None:
        if current_id is None or current_id == 0:
            return
        block = " ".join(current_block).lower()
        if "scrcpy" in block and ("type virtual" in block or "displayinfo" in block):
            ids.append(current_id)

    for line in output.splitlines():
        match = re.search(r"Display id (\d+):|displayId[ =](\d+)|Display #(\d+)", line)
        if match:
            flush()
            current_id = int(next(group for group in match.groups() if group is not None))
            current_block = [line]
        elif current_id is not None:
            current_block.append(line)
    flush()
    return sorted(set(ids))


def _input_method_visible(output: str) -> bool:
    visible_markers = [
        "mInputShown=true",
        "mIsInputViewShown=true",
        "mWindowVisible=true",
        "inputShown=true",
    ]
    if any(marker in output for marker in visible_markers):
        return True
    match = re.search(r"mImeWindowVis=0x([0-9a-fA-F]+)", output)
    return bool(match and int(match.group(1), 16) != 0)


def _input_method_display_id(output: str) -> int | None:
    display_patterns = [
        r"mImeDisplayId=(-?\d+)",
        r"imeDisplayId=(-?\d+)",
        r"mCurTokenDisplayId=(-?\d+)",
        r"mTargetDisplayId=(-?\d+)",
        r"mDisplayId=(-?\d+)",
        r"displayId[= ](-?\d+)",
        r"display id: (-?\d+)",
    ]
    for pattern in display_patterns:
        match = re.search(pattern, output, re.IGNORECASE)
        if not match:
            continue
        value = int(match.group(1))
        return value if value >= 0 else None
    return None


def _input_method_targets_display(output: str, display_id: int) -> bool:
    display_patterns = [
        rf"displayId[= ]{display_id}\b",
        rf"mDisplayId={display_id}\b",
        rf"mImeDisplayId={display_id}\b",
        rf"mCurTokenDisplayId={display_id}\b",
        rf"imeDisplayId={display_id}\b",
        rf"display id: {display_id}\b",
    ]
    if any(re.search(pattern, output, re.IGNORECASE) for pattern in display_patterns):
        return True

    ime_display_id = _input_method_display_id(output)
    if ime_display_id is not None:
        return ime_display_id == display_id

    mentions_other_display = re.search(r"displayId[= ]\d+|mDisplayId=\d+|mImeDisplayId=\d+", output)
    return not mentions_other_display and display_id != 0


def _is_adb_input_text_safe(text: str) -> bool:
    try:
        text.encode("ascii")
    except UnicodeEncodeError:
        return False
    return "\n" not in text and "\r" not in text


def _is_emulator_device(device_id: str | None) -> bool:
    return bool(device_id and device_id.startswith("emulator-"))


def _current_ime_is_adb_keyboard(device_id: str | None) -> bool:
    result = run_shell(
        ["settings", "get", "secure", "default_input_method"],
        device_id=device_id,
        timeout=10,
        check=False,
    )
    return "com.android.adbkeyboard/.AdbIME" in result.output


def _escape_input_text(text: str) -> str:
    # Android input text treats spaces as %s and has limited shell-level escaping.
    return (
        text.replace("%", "%25")
        .replace("\\", "\\\\")
        .replace(" ", "%s")
        .replace("&", "\\&")
        .replace("<", "\\<")
        .replace(">", "\\>")
        .replace("|", "\\|")
        .replace(";", "\\;")
        .replace('"', '\\"')
    )


def _extract_display_block(output: str, display_id: int) -> str:
    marker = f"displayId={display_id}"
    index = output.find(marker)
    if index < 0:
        marker = f"Display #{display_id}"
        index = output.find(marker)
    if index < 0:
        return output
    next_display = output.find("Display #", index + len(marker))
    if next_display < 0:
        return output[index:]
    return output[index:next_display]
