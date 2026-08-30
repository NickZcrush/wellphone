"""Small ADB helpers used by the virtual-display executor."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class CommandResult:
    args: list[str]
    returncode: int
    stdout: str
    stderr: str

    @property
    def output(self) -> str:
        return (self.stdout + self.stderr).strip()


class AdbError(RuntimeError):
    """Raised when an ADB command fails."""


ROOT = Path(__file__).resolve().parents[2]
LOCAL_ADB = ROOT / "tools" / "platform-tools" / "adb"
LOCAL_ANDROID_HOME = ROOT / ".android-home"


def adb_path() -> str | None:
    configured = os.getenv("ADB")
    if configured:
        return configured
    from_env = shutil.which("adb")
    if from_env:
        return from_env
    if LOCAL_ADB.exists():
        return str(LOCAL_ADB)
    return None


def android_home_path() -> str:
    LOCAL_ANDROID_HOME.mkdir(exist_ok=True)
    return str(LOCAL_ANDROID_HOME)


def adb_available() -> bool:
    return adb_path() is not None


def adb_prefix(device_id: str | None = None) -> list[str]:
    adb = adb_path()
    if not adb:
        raise AdbError("adb not found. Install Android platform-tools or set PATH/ADB.")
    prefix = [adb]
    if device_id:
        prefix += ["-s", device_id]
    return prefix


def run_adb(
    args: list[str],
    *,
    device_id: str | None = None,
    timeout: int = 20,
    check: bool = True,
    text: bool = True,
) -> CommandResult:
    cmd = adb_prefix(device_id) + args
    env = os.environ.copy()
    LOCAL_ANDROID_HOME.mkdir(exist_ok=True)
    env["HOME"] = str(LOCAL_ANDROID_HOME)
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=text,
        timeout=timeout,
        env=env,
    )
    stdout = proc.stdout if isinstance(proc.stdout, str) else proc.stdout.decode()
    stderr = proc.stderr if isinstance(proc.stderr, str) else proc.stderr.decode()
    result = CommandResult(cmd, proc.returncode, stdout, stderr)
    if check and proc.returncode != 0:
        raise AdbError(f"ADB command failed ({proc.returncode}): {' '.join(cmd)}\n{result.output}")
    return result


def run_shell(
    shell_args: list[str],
    *,
    device_id: str | None = None,
    timeout: int = 20,
    check: bool = True,
) -> CommandResult:
    return run_adb(["shell", *shell_args], device_id=device_id, timeout=timeout, check=check)
