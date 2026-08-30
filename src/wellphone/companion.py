"""ADB bridge for the Wellphone Android companion app."""

from __future__ import annotations

import re
from dataclasses import dataclass

from .adb import AdbError, run_shell


PACKAGE = "dev.wellphone.companion"
COMMAND_ACTIVITY = f"{PACKAGE}/.CommandActivity"
COMMAND_RECEIVER = f"{PACKAGE}/.CommandReceiver"
ACTION_SET_TEXT = "dev.wellphone.companion.SET_TEXT"
ACTION_PING = "dev.wellphone.companion.PING"
ACTION_DUMP_WINDOWS = "dev.wellphone.companion.DUMP_WINDOWS"
ACTION_PROBE_EDITABLE = "dev.wellphone.companion.PROBE_EDITABLE"


@dataclass(frozen=True)
class CompanionResult:
    ok: bool
    detail: str


def companion_status(device_id: str | None = None) -> list[CompanionResult]:
    statuses: list[CompanionResult] = []
    installed = run_shell(["pm", "path", PACKAGE], device_id=device_id, timeout=5, check=False)
    statuses.append(CompanionResult(installed.returncode == 0 and bool(installed.output), installed.output or "not installed"))

    enabled = run_shell(
        ["settings", "get", "secure", "enabled_accessibility_services"],
        device_id=device_id,
        timeout=5,
        check=False,
    )
    enabled_value = enabled.output or ""
    statuses.append(
        CompanionResult(
            f"{PACKAGE}/" in enabled_value,
            enabled_value or "no enabled accessibility services",
        )
    )

    ping = _broadcast(ACTION_PING, device_id=device_id)
    if not ping.ok:
        activity_ping = run_shell(
            ["am", "start", "-W", "-n", COMMAND_ACTIVITY, "-a", ACTION_PING],
            device_id=device_id,
            timeout=8,
            check=False,
        )
        ping = CompanionResult(
            activity_ping.returncode == 0 and _activity_ok(activity_ping.output),
            activity_ping.output or ping.detail or f"exit {activity_ping.returncode}",
        )
    statuses.append(ping)
    return statuses


def set_text_on_display(
    text: str,
    *,
    display_id: int,
    x: int | None = None,
    y: int | None = None,
    device_id: str | None = None,
) -> CompanionResult:
    args = ["--ei", "display_id", str(display_id), "--es", "text", text]
    if x is not None and y is not None:
        args.extend(["--ei", "x", str(x), "--ei", "y", str(y)])

    result = _broadcast(ACTION_SET_TEXT, *args, device_id=device_id, timeout=10)
    if result.ok:
        return result
    return result


def probe_editable_on_display(
    *,
    display_id: int,
    x: int,
    y: int,
    device_id: str | None = None,
) -> CompanionResult:
    return _broadcast(
        ACTION_PROBE_EDITABLE,
        "--ei",
        "display_id",
        str(display_id),
        "--ei",
        "x",
        str(x),
        "--ei",
        "y",
        str(y),
        device_id=device_id,
        timeout=5,
    )


def dump_windows(device_id: str | None = None) -> CompanionResult:
    result = _broadcast(ACTION_DUMP_WINDOWS, device_id=device_id, timeout=10)
    if result.ok:
        return result

    try:
        fallback = run_shell(
            ["am", "start", "-W", "-n", COMMAND_ACTIVITY, "-a", ACTION_DUMP_WINDOWS],
            device_id=device_id,
            timeout=10,
            check=False,
        )
    except AdbError as exc:
        return CompanionResult(False, str(exc))
    activity_ok = fallback.returncode == 0 and _activity_ok(fallback.output)
    last_result = _read_last_result(device_id)
    if last_result:
        parsed_ok = "ok=true" in last_result.splitlines()[:1]
        return CompanionResult(activity_ok and parsed_ok, last_result)
    return CompanionResult(activity_ok, fallback.output or f"exit {fallback.returncode}")


def _broadcast(
    action: str,
    *extra_args: str,
    device_id: str | None = None,
    timeout: int = 8,
) -> CompanionResult:
    try:
        result = run_shell(
            ["am", "broadcast", "--include-stopped-packages", "-a", action, "-n", COMMAND_RECEIVER, *extra_args],
            device_id=device_id,
            timeout=timeout,
            check=False,
        )
    except AdbError as exc:
        return CompanionResult(False, str(exc))
    ok = result.returncode == 0 and "Broadcast completed: result=1" in result.output
    return CompanionResult(ok, _broadcast_data(result.output) or result.output or f"exit {result.returncode}")


def _broadcast_data(output: str) -> str:
    match = re.search(r'data="(.*)"(?:,\s+extras:|$)', output, re.DOTALL)
    if not match:
        return ""
    return match.group(1)


def _activity_ok(output: str) -> bool:
    if "Error:" in output or "Exception" in output:
        return False
    return "Status: ok" in output or "Complete" in output or "ThisTime:" in output


def _read_last_result(device_id: str | None = None) -> str:
    result = run_shell(
        ["run-as", PACKAGE, "cat", "files/last_result.txt"],
        device_id=device_id,
        timeout=5,
        check=False,
    )
    if result.returncode != 0:
        return ""
    return result.output
