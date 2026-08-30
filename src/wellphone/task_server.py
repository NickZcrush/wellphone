"""HTTP task bridge used by the Android companion control surface."""

from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from .adb import run_adb
from .autoglm_runner import run_task
from .notification import notify_result
from .virtual_display_device import resolve_display_id

MODE_EMULATOR = "emulator"
MODE_PHONE = "phone"
VALID_MODES = {MODE_EMULATOR, MODE_PHONE}


@dataclass
class TaskRecord:
    id: str
    task: str
    mode: str = MODE_EMULATOR
    base_url: str = ""
    model: str = ""
    api_key: str = ""
    status: str = "queued"
    result: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task": self.task,
            "mode": self.mode,
            "status": self.status,
            "result": self.result,
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class TaskStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tasks: dict[str, TaskRecord] = {}
        self._next_id = 1
        self._running_id: str | None = None

    def create(
        self,
        task: str,
        *,
        mode: str,
        base_url: str = "",
        model: str = "",
        api_key: str = "",
    ) -> TaskRecord | None:
        with self._lock:
            if self._running_id is not None:
                return None
            task_id = str(self._next_id)
            self._next_id += 1
            record = TaskRecord(
                id=task_id,
                task=task,
                mode=mode,
                base_url=base_url,
                model=model,
                api_key=api_key,
            )
            self._tasks[task_id] = record
            self._running_id = task_id
            return record

    def get(self, task_id: str) -> TaskRecord | None:
        with self._lock:
            return self._tasks.get(task_id)

    def latest(self) -> TaskRecord | None:
        with self._lock:
            if not self._tasks:
                return None
            return self._tasks[sorted(self._tasks, key=lambda value: int(value))[-1]]

    def update(self, task_id: str, *, status: str, result: str = "", error: str = "") -> None:
        with self._lock:
            record = self._tasks[task_id]
            record.status = status
            record.result = result
            record.error = error
            record.updated_at = time.time()
            if status in {"done", "error"} and self._running_id == task_id:
                self._running_id = None


@dataclass(frozen=True)
class TaskServerConfig:
    executor_device_id: str
    phone_device_id: str | None
    phone_display_id: str
    phone_scrcpy_snapshot_seconds: float
    display_id: int
    base_url: str | None
    model: str | None
    api_key: str | None
    max_steps: int
    lang: str
    text_input_mode: str
    pointer_source: str
    keyboard_guard: bool


def run_task_server(*, host: str, port: int, config: TaskServerConfig) -> None:
    store = TaskStore()

    class Handler(BaseHTTPRequestHandler):
        server_version = "WellphoneTaskServer/0.1"

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path == "/health":
                self._json(HTTPStatus.OK, {"ok": True})
                return
            if parsed.path == "/tasks/latest":
                record = store.latest()
                self._json(HTTPStatus.OK, {"task": record.to_json() if record else None})
                return
            if parsed.path.startswith("/tasks/"):
                task_id = parsed.path.rsplit("/", 1)[-1]
                record = store.get(task_id)
                if record is None:
                    self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "task not found"})
                    return
                self._json(HTTPStatus.OK, {"task": record.to_json()})
                return
            self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            if parsed.path != "/tasks":
                self._json(HTTPStatus.NOT_FOUND, {"ok": False, "error": "not found"})
                return
            payload = self._read_payload()
            task = str(payload.get("task", "")).strip()
            if not task:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "task is required"})
                return
            mode = str(payload.get("mode", MODE_EMULATOR)).strip() or MODE_EMULATOR
            if mode not in VALID_MODES:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": f"invalid mode: {mode}"})
                return
            base_url = str(payload.get("base_url", "")).strip()
            model = str(payload.get("model", "")).strip()
            api_key = str(payload.get("api_key", "")).strip()
            if not api_key and not config.api_key:
                self._json(HTTPStatus.BAD_REQUEST, {"ok": False, "error": "api_key is required"})
                return
            record = store.create(task, mode=mode, base_url=base_url, model=model, api_key=api_key)
            if record is None:
                self._json(HTTPStatus.CONFLICT, {"ok": False, "error": "another task is already running"})
                return
            threading.Thread(target=_run_record, args=(store, record, config), daemon=True).start()
            self._json(HTTPStatus.ACCEPTED, {"ok": True, "task": record.to_json()})

        def log_message(self, format: str, *args: Any) -> None:
            print(f"{self.address_string()} - {format % args}", flush=True)

        def _read_payload(self) -> dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            data = self.rfile.read(length).decode("utf-8") if length else ""
            content_type = self.headers.get("Content-Type", "")
            if "application/json" in content_type:
                return json.loads(data or "{}")
            form = parse_qs(data)
            return {key: values[-1] for key, values in form.items()}

        def _json(self, status: HTTPStatus, value: dict[str, Any]) -> None:
            data = json.dumps(value, ensure_ascii=False).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    server = ThreadingHTTPServer((host, port), Handler)
    print(f"Wellphone task server listening on http://{host}:{port}", flush=True)
    print(
        f"Executor: device={config.executor_device_id} display={config.display_id} "
        f"text={config.text_input_mode}",
        flush=True,
    )
    print(
        f"Phone virtual display: device={config.phone_device_id or 'auto'} "
        f"display={config.phone_display_id}",
        flush=True,
    )
    server.serve_forever()


def _run_record(store: TaskStore, record: TaskRecord, config: TaskServerConfig) -> None:
    store.update(record.id, status="running")
    try:
        executor = _executor_for_record(record, config)
        result = run_task(
            record.task,
            display_id=executor.display_id,
            device_id=executor.device_id,
            base_url=record.base_url or config.base_url,
            model=record.model or config.model,
            api_key=record.api_key or config.api_key,
            max_steps=config.max_steps,
            lang=config.lang,
            text_input_mode=executor.text_input_mode,
            pointer_source=executor.pointer_source,
            keyboard_guard=executor.keyboard_guard,
            scrcpy_snapshot=executor.scrcpy_snapshot,
            scrcpy_snapshot_seconds=executor.scrcpy_snapshot_seconds,
        )
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        store.update(record.id, status="error", error=message)
        notify_result(message, title="Wellphone", subtitle="任务失败", device_id=_notification_device(record, config))
        return
    store.update(record.id, status="done", result=result)
    notify_result(result, title="Wellphone", subtitle="任务完成", device_id=executor.device_id)


@dataclass(frozen=True)
class TaskExecutor:
    device_id: str
    display_id: int
    text_input_mode: str
    pointer_source: str
    keyboard_guard: bool
    scrcpy_snapshot: bool = False
    scrcpy_snapshot_seconds: float = 1.0


def _executor_for_record(record: TaskRecord, config: TaskServerConfig) -> TaskExecutor:
    if record.mode == MODE_PHONE:
        phone_device_id = config.phone_device_id or _first_connected_phone(config.executor_device_id)
        if not phone_device_id:
            raise RuntimeError("No physical phone found for phone virtual-display mode")
        phone_display_id = resolve_display_id(config.phone_display_id, phone_device_id)
        return TaskExecutor(
            device_id=phone_device_id,
            display_id=phone_display_id,
            text_input_mode="ime",
            pointer_source="touchscreen",
            keyboard_guard=False,
            scrcpy_snapshot=True,
            scrcpy_snapshot_seconds=config.phone_scrcpy_snapshot_seconds,
        )
    return TaskExecutor(
        device_id=config.executor_device_id,
        display_id=config.display_id,
        text_input_mode=config.text_input_mode,
        pointer_source=config.pointer_source,
        keyboard_guard=config.keyboard_guard,
    )


def _first_connected_phone(executor_device_id: str | None = None) -> str | None:
    result = run_adb(["devices"], device_id=None, check=False)
    for line in result.output.splitlines():
        parts = line.split()
        if len(parts) < 2 or parts[1] != "device":
            continue
        device_id = parts[0]
        if device_id.startswith("emulator-") or device_id == executor_device_id:
            continue
        return device_id
    return None


def _notification_device(record: TaskRecord, config: TaskServerConfig) -> str:
    if record.mode == MODE_PHONE:
        return config.phone_device_id or _first_connected_phone(config.executor_device_id) or config.executor_device_id
    return config.executor_device_id
