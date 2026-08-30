"""Completion notifications for Wellphone CLI runs."""

from __future__ import annotations

import json
import platform
import shlex
import shutil
import subprocess
from dataclasses import dataclass

from .adb import AdbError, run_adb, run_shell

ANDROID_NOTIFICATION_CHARS = 900
DESKTOP_NOTIFICATION_CHARS = 180


@dataclass(frozen=True)
class NotifyStatus:
    channel: str
    ok: bool
    detail: str


def notify_result(
    result: str,
    *,
    title: str = "Wellphone",
    subtitle: str = "任务完成",
    device_id: str | None = None,
    phone_device_ids: list[str] | None = None,
    auto_phone_notify: bool = True,
    foreground_android: bool = False,
) -> list[NotifyStatus]:
    android_body = _android_text(result)
    desktop_body = _one_line(result, DESKTOP_NOTIFICATION_CHARS)
    android_targets = [device_id]
    if phone_device_ids is not None:
        android_targets.extend(phone_device_ids)
    elif auto_phone_notify:
        android_targets.extend(_auto_phone_targets(device_id))

    statuses = [
        _notify_android(title, android_body, device_id=target, foreground=foreground_android and target == device_id)
        for target in _unique_targets(android_targets)
    ]
    statuses.append(_notify_desktop(title, subtitle, desktop_body))
    if not any(status.ok for status in statuses):
        print("\a", end="")
    return statuses


def _notify_android(title: str, body: str, *, device_id: str | None, foreground: bool = False) -> NotifyStatus:
    channel = f"android:{device_id}" if device_id else "android"
    chunks = _chunk_text(body, ANDROID_NOTIFICATION_CHARS)
    last_detail = ""
    for index, chunk in enumerate(chunks, start=1):
        chunk_title = title if len(chunks) == 1 else f"{title} {index}/{len(chunks)}"
        tag = "wellphone" if len(chunks) == 1 else f"wellphone-{index}"
        posted, detail = _post_android_notification(chunk_title, tag, chunk, device_id=device_id)
        last_detail = detail
        if not posted:
            return NotifyStatus(channel, False, detail)
    if foreground:
        foreground_status = _show_android_notifications(device_id=device_id)
        if not foreground_status.ok:
            return NotifyStatus(
                channel,
                True,
                f"posted {len(chunks)} Android notification(s); foreground display failed: {foreground_status.detail}",
            )
        return NotifyStatus(channel, True, f"posted {len(chunks)} Android notification(s) and opened shade")
    return NotifyStatus(channel, True, f"posted {len(chunks)} Android notification(s)")


def _post_android_notification(
    title: str,
    tag: str,
    body: str,
    *,
    device_id: str | None,
) -> tuple[bool, str]:
    commands = [
        ["cmd", "notification", "post", "-S", "bigtext", "-t", title, tag, body],
        ["cmd", "notification", "post", "-t", title, tag, body],
    ]
    last_detail = "not attempted"
    for command in commands:
        try:
            result = run_adb(["shell", _shell_command(command)], device_id=device_id, timeout=8, check=False)
        except AdbError as exc:
            return False, str(exc)
        last_detail = _one_line(result.output or f"exit {result.returncode}", 220)
        if result.returncode == 0:
            return True, last_detail
    return False, last_detail


def _shell_command(args: list[str]) -> str:
    return " ".join(shlex.quote(arg) for arg in args)


def _auto_phone_targets(device_id: str | None) -> list[str]:
    if device_id and not device_id.startswith("emulator-"):
        return []
    try:
        result = run_adb(["devices"], device_id=None, timeout=5, check=False)
    except AdbError:
        return []
    devices: list[str] = []
    for line in result.output.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device" and not parts[0].startswith("emulator-"):
            devices.append(parts[0])
    return devices


def _unique_targets(targets: list[str | None]) -> list[str | None]:
    seen: set[str | None] = set()
    unique: list[str | None] = []
    for target in targets:
        if target in seen:
            continue
        seen.add(target)
        unique.append(target)
    return unique


def _show_android_notifications(*, device_id: str | None) -> NotifyStatus:
    try:
        result = run_shell(["cmd", "statusbar", "expand-notifications"], device_id=device_id, timeout=5, check=False)
    except AdbError as exc:
        return NotifyStatus("android-foreground", False, str(exc))
    if result.returncode == 0:
        return NotifyStatus("android-foreground", True, "opened Android notification shade")
    return NotifyStatus("android-foreground", False, _one_line(result.output or f"exit {result.returncode}", 220))


def _notify_desktop(title: str, subtitle: str, body: str) -> NotifyStatus:
    system = platform.system()
    if system == "Darwin":
        return _notify_macos(title, subtitle, body)
    if system == "Linux":
        return _notify_linux(title, f"{subtitle}: {body}")
    return NotifyStatus("desktop", False, f"unsupported platform: {system}")


def _notify_macos(title: str, subtitle: str, body: str) -> NotifyStatus:
    terminal_notifier = shutil.which("terminal-notifier")
    if terminal_notifier:
        proc = subprocess.run(
            [terminal_notifier, "-title", title, "-subtitle", subtitle, "-message", body],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if proc.returncode == 0:
            return NotifyStatus("desktop", True, "sent via terminal-notifier")

    osascript = shutil.which("osascript")
    if not osascript:
        return NotifyStatus("desktop", False, "osascript not found")

    script = (
        "const app = Application.currentApplication();"
        "app.includeStandardAdditions = true;"
        f"app.displayNotification({json.dumps(body)}, "
        f"{{withTitle: {json.dumps(title)}, subtitle: {json.dumps(subtitle)}}});"
    )
    proc = subprocess.run(
        [osascript, "-l", "JavaScript", "-e", script],
        capture_output=True,
        text=True,
        timeout=5,
    )
    if proc.returncode == 0:
        return NotifyStatus("desktop", True, "sent via osascript")
    return NotifyStatus("desktop", False, _one_line((proc.stderr or proc.stdout).strip(), 220))


def _notify_linux(title: str, body: str) -> NotifyStatus:
    notify_send = shutil.which("notify-send")
    if not notify_send:
        return NotifyStatus("desktop", False, "notify-send not found")
    proc = subprocess.run([notify_send, title, body], capture_output=True, text=True, timeout=5)
    if proc.returncode == 0:
        return NotifyStatus("desktop", True, "sent via notify-send")
    return NotifyStatus("desktop", False, _one_line((proc.stderr or proc.stdout).strip(), 220))


def _android_text(value: str) -> str:
    text = str(value).replace("\x00", "")
    lines = [" ".join(line.split()) for line in text.splitlines()]
    compact = "\n".join(line for line in lines if line)
    return compact or "(empty result)"


def _chunk_text(value: str, limit: int) -> list[str]:
    if len(value) <= limit:
        return [value]
    chunks: list[str] = []
    remaining = value
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining)
            break
        split_at = remaining.rfind("\n", 0, limit)
        if split_at < limit // 2:
            split_at = remaining.rfind("。", 0, limit)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    return chunks


def _one_line(value: str, limit: int) -> str:
    text = " ".join(str(value).split())
    if len(text) <= limit:
        return text
    return text[: limit - 3] + "..."
