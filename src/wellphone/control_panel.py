"""Local browser control panel for the Wellphone virtual display."""

from __future__ import annotations

import base64
import json
import tempfile
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .virtual_display_device import VirtualDisplayDeviceFactory, resolve_display_id


class ControlState:
    def __init__(
        self,
        *,
        display_id: int,
        device_id: str | None,
        scrcpy_snapshot_seconds: float,
    ) -> None:
        self.display_id = display_id
        self.device_id = device_id
        self.factory = VirtualDisplayDeviceFactory(
            display_id,
            device_id=device_id,
            scrcpy_snapshot=True,
            scrcpy_snapshot_seconds=scrcpy_snapshot_seconds,
        )
        self.width = 1080
        self.height = 1920
        self.last_status = "ready"

    def snapshot_png(self) -> bytes:
        path = Path(tempfile.gettempdir()) / f"wellphone_control_{self.display_id}.png"
        shot = self.factory.get_scrcpy_snapshot_screenshot(output_path=str(path), timeout=15)
        self.width = shot.width
        self.height = shot.height
        self.last_status = f"updated {time.strftime('%H:%M:%S')}"
        return path.read_bytes()

    def tap_normalized(self, x: float, y: float) -> None:
        px = max(0, min(self.width - 1, int(x * self.width)))
        py = max(0, min(self.height - 1, int(y * self.height)))
        self.factory.tap(px, py, self.device_id)
        self.last_status = f"tap {px},{py}"

    def back(self) -> None:
        self.factory.back(self.device_id)
        self.last_status = "back"

    def home(self) -> None:
        self.factory.home(self.device_id)
        self.last_status = "home"


class ControlServer(ThreadingHTTPServer):
    def __init__(self, server_address: tuple[str, int], state: ControlState) -> None:
        super().__init__(server_address, ControlHandler)
        self.state = state


class ControlHandler(BaseHTTPRequestHandler):
    server: ControlServer

    def do_GET(self) -> None:
        if self.path == "/" or self.path.startswith("/?"):
            self._send_html()
            return
        if self.path.startswith("/screen.png"):
            self._send_snapshot()
            return
        if self.path == "/api/state":
            self._send_json(
                {
                    "displayId": self.server.state.display_id,
                    "width": self.server.state.width,
                    "height": self.server.state.height,
                    "status": self.server.state.last_status,
                }
            )
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def do_POST(self) -> None:
        if self.path == "/api/tap":
            payload = self._read_json()
            self.server.state.tap_normalized(float(payload["x"]), float(payload["y"]))
            self._send_json({"ok": True, "status": self.server.state.last_status})
            return
        if self.path == "/api/action":
            payload = self._read_json()
            action = payload.get("action")
            if action == "back":
                self.server.state.back()
            elif action == "home":
                self.server.state.home()
            else:
                self._send_json({"ok": False, "error": f"unknown action: {action}"}, HTTPStatus.BAD_REQUEST)
                return
            self._send_json({"ok": True, "status": self.server.state.last_status})
            return
        self.send_error(HTTPStatus.NOT_FOUND)

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_html(self) -> None:
        html = _html(self.server.state.display_id)
        data = html.encode("utf-8")
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_snapshot(self) -> None:
        try:
            data = self.server.state.snapshot_png()
        except Exception as exc:
            self._send_json({"ok": False, "error": str(exc)}, HTTPStatus.INTERNAL_SERVER_ERROR)
            return
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "image/png")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8") or "{}")

    def _send_json(self, payload: dict[str, Any], status: HTTPStatus = HTTPStatus.OK) -> None:
        data = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def run_control_panel(
    *,
    host: str,
    port: int,
    display_id: str,
    device_id: str | None,
    scrcpy_snapshot_seconds: float,
) -> None:
    resolved_display_id = resolve_display_id(display_id, device_id)
    state = ControlState(
        display_id=resolved_display_id,
        device_id=device_id,
        scrcpy_snapshot_seconds=scrcpy_snapshot_seconds,
    )
    server = ControlServer((host, port), state)
    url = f"http://{host}:{server.server_port}"
    print(f"Wellphone control panel: {url}", flush=True)
    print(f"Display id: {resolved_display_id}", flush=True)
    print("Click the screen to tap. Use the bottom bar for Back and Home.", flush=True)
    server.serve_forever()


def _html(display_id: int) -> str:
    encoded_id = base64.b64encode(str(display_id).encode("ascii")).decode("ascii")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>Wellphone Control</title>
  <style>
    :root {{
      color-scheme: dark;
      --bg: #101214;
      --panel: #171a1d;
      --line: #2c3238;
      --text: #f4f7f8;
      --muted: #96a0aa;
      --accent: #30c6a5;
      --danger: #f17f62;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      background: var(--bg);
      color: var(--text);
      font-family: ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      min-height: 100vh;
      display: grid;
      grid-template-rows: auto 1fr auto;
    }}
    header {{
      min-height: 44px;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 12px;
      padding: 8px 12px;
      border-bottom: 1px solid var(--line);
      background: var(--panel);
      font-size: 13px;
    }}
    #status {{ color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }}
    main {{
      min-height: 0;
      display: grid;
      place-items: center;
      padding: 10px;
      overflow: hidden;
    }}
    #screen {{
      max-width: 100%;
      max-height: calc(100vh - 116px);
      width: auto;
      height: auto;
      object-fit: contain;
      background: #000;
      border: 1px solid var(--line);
      cursor: crosshair;
      touch-action: manipulation;
    }}
    footer {{
      height: 62px;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 1px;
      border-top: 1px solid var(--line);
      background: var(--line);
    }}
    button {{
      appearance: none;
      border: 0;
      color: var(--text);
      background: var(--panel);
      font: inherit;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      gap: 10px;
      min-width: 0;
      cursor: pointer;
    }}
    button:hover {{ background: #20252a; }}
    button:active {{ background: #293039; }}
    .icon {{ font-size: 24px; line-height: 1; }}
    #refresh {{
      width: 36px;
      height: 32px;
      border: 1px solid var(--line);
      border-radius: 6px;
      color: var(--accent);
    }}
  </style>
</head>
<body data-display="{encoded_id}">
  <header>
    <div>Wellphone Display {display_id}</div>
    <div id="status">loading</div>
    <button id="refresh" title="刷新画面" aria-label="刷新画面">↻</button>
  </header>
  <main>
    <img id="screen" alt="Virtual display screen">
  </main>
  <footer>
    <button id="back" title="返回" aria-label="返回"><span class="icon">←</span><span>返回</span></button>
    <button id="home" title="一键到桌面" aria-label="一键到桌面"><span class="icon">⌂</span><span>桌面</span></button>
  </footer>
  <script>
    const screen = document.getElementById('screen');
    const statusEl = document.getElementById('status');
    let busy = false;

    async function refresh(label = 'refreshing') {{
      statusEl.textContent = label;
      screen.src = '/screen.png?t=' + Date.now();
    }}

    screen.addEventListener('load', () => {{
      statusEl.textContent = 'ready';
      busy = false;
    }});

    screen.addEventListener('error', () => {{
      statusEl.textContent = 'snapshot failed';
      busy = false;
    }});

    screen.addEventListener('click', async (event) => {{
      if (busy) return;
      const rect = screen.getBoundingClientRect();
      const x = (event.clientX - rect.left) / rect.width;
      const y = (event.clientY - rect.top) / rect.height;
      busy = true;
      statusEl.textContent = 'tap';
      await fetch('/api/tap', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{x, y}})
      }});
      setTimeout(() => refresh('updating'), 260);
    }});

    async function action(name) {{
      if (busy) return;
      busy = true;
      statusEl.textContent = name;
      await fetch('/api/action', {{
        method: 'POST',
        headers: {{'Content-Type': 'application/json'}},
        body: JSON.stringify({{action: name}})
      }});
      setTimeout(() => refresh('updating'), 320);
    }}

    document.getElementById('back').addEventListener('click', () => action('back'));
    document.getElementById('home').addEventListener('click', () => action('home'));
    document.getElementById('refresh').addEventListener('click', () => refresh());
    refresh();
  </script>
</body>
</html>"""
