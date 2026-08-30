"""Run Open-AutoGLM against Wellphone's virtual-display backend."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from .virtual_display_device import VirtualDisplayDeviceFactory, enable_soft_keyboard_with_hardware


ROOT = Path(__file__).resolve().parents[2]
OPEN_AUTOGLM = ROOT / "vendor" / "Open-AutoGLM"

WELLPHONE_PROMPT_SUFFIX = """

Wellphone virtual-display rules:
- The phone owner may be actively typing on the physical display. Do not rely on a visible soft
  keyboard, ADB Keyboard, or input-method switching.
- Text is injected by the Wellphone backend without using the user's keyboard whenever possible.
- Treat text entry as direct fill: when a task says to search, write, record, or enter some text,
  use Type with the final text and let the Wellphone companion set the target field value directly.
- If a custom keyboard, 9-key keyboard, full keyboard, or IME panel is visible, ignore its keys for
  text entry. Never tap keyboard letters to compose text. Use Type with the complete final text.
- For text fields, use Type directly instead of tapping into the field first; the Wellphone companion
  can set text without opening Android's system IME. Do not open the soft keyboard just to type.
- Do not use Android clipboard copy/paste for text entry unless explicitly requested; clipboard,
  paste, and IME focus are global on many phones.
- For web search tasks in Chrome, prefer entering the final query directly and let the backend use
  a browser intent when that avoids the system IME.
- If a text field cannot be filled safely without the system IME, finish with a clear explanation
  instead of repeatedly tapping or waiting for a keyboard.
- The backend protects the phone owner's physical-display keyboard. Do not attempt to keep a soft
  keyboard open as part of the task.
- The phone owner may keep typing on the physical display while the backend injects virtual-display
  input through display-scoped commands or app intents.
- If the current app is a launcher/home screen such as com.zte.mifavor.launcher and the task needs
  another app, do not Wait for it to load. Use Launch again or finish with a launch failure reason.
"""

WELLPHONE_EMULATOR_IME_PROMPT_SUFFIX = """

Wellphone isolated-emulator rules:
- The executor is an Android emulator, isolated from the owner's physical phone keyboard.
- It is safe to tap editable fields and let the emulator show its own soft keyboard.
- For text fields, focus the target field with Tap when needed, then use Type with the final text.
- If a custom keyboard, 9-key keyboard, full keyboard, or IME panel is visible, do not tap its keys
  character by character. Use Type with the complete final text.
- Text entry may use emulator clipboard paste or display-scoped ADB input. This does not affect the
  owner's physical phone keyboard.
- If a task says to search, write, record, or enter text, make sure the target field is focused before
  Type unless the app already shows a focused cursor.
- If the current app is a launcher/home screen and the task needs another app, do not Wait for it to
  load. Use Launch again or finish with a launch failure reason.
"""

WELLPHONE_STEP_HINT = (
    "Wellphone text rule: if a search box or input field is active, enter text with "
    'do(action="Type", text="complete text"). Do not tap visible keyboard keys, 9-key '
    "layouts, or IME buttons character by character."
)


def ensure_autoglm_on_path() -> None:
    path = str(OPEN_AUTOGLM)
    if path not in sys.path:
        sys.path.insert(0, path)


def install_virtual_display_backend(factory: VirtualDisplayDeviceFactory) -> None:
    """Monkey-patch Open-AutoGLM's global device factory lookup.

    Open-AutoGLM captures ``get_device_factory`` in both ``agent.py`` and
    ``actions/handler.py``. Patching both keeps the upstream code untouched.
    """

    ensure_autoglm_on_path()
    import phone_agent.actions.handler as handler_module
    import phone_agent.agent as agent_module
    import phone_agent.device_factory as device_factory_module

    device_factory_module._device_factory = factory
    device_factory_module.get_device_factory = lambda: factory
    agent_module.get_device_factory = lambda: factory
    handler_module.get_device_factory = lambda: factory


def run_task(
    task: str,
    *,
    display_id: int,
    device_id: str | None = None,
    base_url: str | None = None,
    model: str | None = None,
    api_key: str | None = None,
    screenshot_record_path: str | None = None,
    scrcpy_snapshot: bool = False,
    scrcpy_snapshot_seconds: float = 1.0,
    keyboard_guard: bool = True,
    text_input_mode: str = "companion",
    pointer_source: str = "touchscreen",
    max_steps: int = 40,
    lang: str = "cn",
) -> str:
    ensure_autoglm_on_path()
    from phone_agent import PhoneAgent
    from phone_agent.agent import AgentConfig
    from phone_agent.model import ModelConfig

    factory = VirtualDisplayDeviceFactory(
        display_id=display_id,
        device_id=device_id,
        screenshot_record_path=screenshot_record_path,
        scrcpy_snapshot=scrcpy_snapshot,
        scrcpy_snapshot_seconds=scrcpy_snapshot_seconds,
        keyboard_guard=keyboard_guard,
        text_input_mode=text_input_mode,
        pointer_source=pointer_source,
    )
    install_virtual_display_backend(factory)
    if text_input_mode == "ime":
        enable_soft_keyboard_with_hardware(device_id)

    model_config = ModelConfig(
        base_url=base_url or os.getenv("PHONE_AGENT_BASE_URL", "https://open.bigmodel.cn/api/paas/v4"),
        api_key=api_key or os.getenv("PHONE_AGENT_API_KEY") or os.getenv("ZAI_API_KEY", "EMPTY"),
        model_name=model or os.getenv("PHONE_AGENT_MODEL", "autoglm-phone"),
        lang=lang,
    )
    prompt_suffix = (
        WELLPHONE_EMULATOR_IME_PROMPT_SUFFIX if text_input_mode == "ime" else WELLPHONE_PROMPT_SUFFIX
    )
    base_prompt = AgentConfig(max_steps=max_steps, device_id=device_id, lang=lang).system_prompt
    agent_config = AgentConfig(
        max_steps=max_steps,
        device_id=device_id,
        lang=lang,
        system_prompt=(base_prompt or "") + prompt_suffix,
    )
    agent = PhoneAgent(model_config=model_config, agent_config=agent_config)
    previous_step_hint = os.environ.get("WELLPHONE_STEP_HINT")
    os.environ["WELLPHONE_STEP_HINT"] = WELLPHONE_STEP_HINT
    try:
        return agent.run(task)
    finally:
        if previous_step_hint is None:
            os.environ.pop("WELLPHONE_STEP_HINT", None)
        else:
            os.environ["WELLPHONE_STEP_HINT"] = previous_step_hint
