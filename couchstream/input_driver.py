"""Cross-platform 2-player virtual input driver (Gamepad x2, Keyboard, Mouse) for Windows & Bazzite Linux."""

from __future__ import annotations

import logging
import platform
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from .config import MAX_PLAYERS

logger = logging.getLogger("couchstream.input")


@dataclass
class GamepadState:
    """Normalized Xbox-style controller state (matches HTML5 Standard Gamepad mapping)."""

    buttons: int = 0  # 16-bit bitmask
    lx: float = 0.0  # -1.0 .. 1.0
    ly: float = 0.0  # -1.0 .. 1.0
    rx: float = 0.0  # -1.0 .. 1.0
    ry: float = 0.0  # -1.0 .. 1.0
    lt: float = 0.0  # 0.0 .. 1.0
    rt: float = 0.0  # 0.0 .. 1.0


# Standard HTML5 Gamepad button indices mapped to bit positions
BTN_A = 1 << 0
BTN_B = 1 << 1
BTN_X = 1 << 2
BTN_Y = 1 << 3
BTN_LB = 1 << 4
BTN_RB = 1 << 5
BTN_LT = 1 << 6
BTN_RT = 1 << 7
BTN_BACK = 1 << 8
BTN_START = 1 << 9
BTN_L3 = 1 << 10
BTN_R3 = 1 << 11
BTN_DPAD_UP = 1 << 12
BTN_DPAD_DOWN = 1 << 13
BTN_DPAD_LEFT = 1 << 14
BTN_DPAD_RIGHT = 1 << 15


class BaseInputBackend:
    """Abstract virtual input backend."""

    name: str = "mock"

    def __init__(self) -> None:
        self.gamepad_states: Dict[int, GamepadState] = {
            slot: GamepadState() for slot in range(1, MAX_PLAYERS + 1)
        }
        self.event_log: List[Dict[str, Any]] = []

    def apply_gamepad(self, slot: int, state: GamepadState) -> None:
        if slot not in self.gamepad_states:
            return
        self.gamepad_states[slot] = state
        self.event_log.append({"t": "gp", "slot": slot, "buttons": state.buttons, "lx": round(state.lx, 3)})

    def apply_key(self, code: str, down: bool) -> None:
        self.event_log.append({"t": "key", "code": code, "down": down})

    def apply_mouse_move(self, dx: int, dy: int) -> None:
        self.event_log.append({"t": "mm", "dx": dx, "dy": dy})

    def apply_mouse_button(self, button: int, down: bool) -> None:
        self.event_log.append({"t": "mb", "button": button, "down": down})

    def apply_mouse_wheel(self, delta_y: int) -> None:
        self.event_log.append({"t": "mw", "dy": delta_y})

    def release_slot(self, slot: int) -> None:
        self.apply_gamepad(slot, GamepadState())

    def close(self) -> None:
        pass


class WindowsInputBackend(BaseInputBackend):
    """Windows native input: Win32 SendInput (KB/Mouse) + vgamepad ViGEmBus (2x Xbox 360 pads)."""

    name = "windows (SendInput + vgamepad)"

    # Browser KeyboardEvent.code -> Win32 Virtual-Key code subset (covers full gaming layout)
    _VK_MAP: Dict[str, int] = {
        "Escape": 0x1B, "Tab": 0x09, "Enter": 0x0D, "Space": 0x20, "Backspace": 0x08,
        "ShiftLeft": 0xA0, "ShiftRight": 0xA1, "ControlLeft": 0xA2, "ControlRight": 0xA3,
        "AltLeft": 0xA4, "AltRight": 0xA5, "CapsLock": 0x14, "ContextMenu": 0x5D,
        "MetaLeft": 0x5B, "MetaRight": 0x5C,  # VK_LWIN / VK_RWIN
        "ArrowUp": 0x26, "ArrowDown": 0x28, "ArrowLeft": 0x25, "ArrowRight": 0x27,
        "Backquote": 0xC0, "Minus": 0xBD, "Equal": 0xBB,
        "BracketLeft": 0xDB, "BracketRight": 0xDD,
        "Semicolon": 0xBA, "Quote": 0xDE, "Backslash": 0xDC,
        "Comma": 0xBC, "Period": 0xBE, "Slash": 0xBF,
        **{f"Key{chr(c)}": c for c in range(ord("A"), ord("Z") + 1)},
        **{f"Digit{d}": ord(str(d)) for d in range(10)},
        **{f"F{n}": 0x6F + n for n in range(1, 13)},
    }

    def __init__(self) -> None:
        super().__init__()
        import ctypes

        self._user32 = ctypes.windll.user32  # type: ignore[attr-defined]
        self._pads: Dict[int, Any] = {}
        try:
            import vgamepad as vg  # type: ignore

            self._vg = vg
            for slot in range(1, MAX_PLAYERS + 1):
                self._pads[slot] = vg.VX360Gamepad()
        except Exception as exc:
            self._vg = None
            logger.warning("vgamepad/ViGEmBus not active (%s) — gamepad injection disabled until installed.", exc)

    def apply_gamepad(self, slot: int, state: GamepadState) -> None:
        super().apply_gamepad(slot, state)
        pad = self._pads.get(slot)
        if pad is None or self._vg is None:
            return
        vg = self._vg
        btn_map = [
            (BTN_A, vg.XUSB_BUTTON.XUSB_GAMEPAD_A),
            (BTN_B, vg.XUSB_BUTTON.XUSB_GAMEPAD_B),
            (BTN_X, vg.XUSB_BUTTON.XUSB_GAMEPAD_X),
            (BTN_Y, vg.XUSB_BUTTON.XUSB_GAMEPAD_Y),
            (BTN_LB, vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_SHOULDER),
            (BTN_RB, vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_SHOULDER),
            (BTN_BACK, vg.XUSB_BUTTON.XUSB_GAMEPAD_BACK),
            (BTN_START, vg.XUSB_BUTTON.XUSB_GAMEPAD_START),
            (BTN_L3, vg.XUSB_BUTTON.XUSB_GAMEPAD_LEFT_THUMB),
            (BTN_R3, vg.XUSB_BUTTON.XUSB_GAMEPAD_RIGHT_THUMB),
            (BTN_DPAD_UP, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_UP),
            (BTN_DPAD_DOWN, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_DOWN),
            (BTN_DPAD_LEFT, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_LEFT),
            (BTN_DPAD_RIGHT, vg.XUSB_BUTTON.XUSB_GAMEPAD_DPAD_RIGHT),
        ]
        for mask, xbtn in btn_map:
            if state.buttons & mask:
                pad.press_button(xbtn)
            else:
                pad.release_button(xbtn)
        pad.left_joystick_float(x_value_float=state.lx, y_value_float=-state.ly)
        pad.right_joystick_float(x_value_float=state.rx, y_value_float=-state.ry)
        pad.left_trigger_float(value_float=state.lt)
        pad.right_trigger_float(value_float=state.rt)
        pad.update()

    def apply_key(self, code: str, down: bool) -> None:
        super().apply_key(code, down)
        vk = self._VK_MAP.get(code)
        if vk is not None:
            flags = 0x0000 if down else 0x0002  # KEYEVENTF_KEYUP
            self._user32.keybd_event(vk, 0, flags, 0)

    def apply_mouse_move(self, dx: int, dy: int) -> None:
        super().apply_mouse_move(dx, dy)
        self._user32.mouse_event(0x0001, int(dx), int(dy), 0, 0)  # MOUSEEVENTF_MOVE

    def apply_mouse_button(self, button: int, down: bool) -> None:
        super().apply_mouse_button(button, down)
        flag_map = {
            0: (0x0002, 0x0004),  # Left
            1: (0x0020, 0x0040),  # Middle
            2: (0x0008, 0x0010),  # Right
        }
        pair = flag_map.get(button)
        if pair:
            self._user32.mouse_event(pair[0] if down else pair[1], 0, 0, 0, 0)

    def apply_mouse_wheel(self, delta_y: int) -> None:
        super().apply_mouse_wheel(delta_y)
        self._user32.mouse_event(0x0800, 0, 0, int(-delta_y), 0)  # MOUSEEVENTF_WHEEL


# Browser KeyboardEvent.code -> Linux evdev key name (subset shared by all backends)
BROWSER_TO_EVDEV_KEY = {
    "Escape": "KEY_ESC", "Tab": "KEY_TAB", "Enter": "KEY_ENTER", "Space": "KEY_SPACE",
    "Backspace": "KEY_BACKSPACE", "CapsLock": "KEY_CAPSLOCK", "ContextMenu": "KEY_COMPOSE",
    "ShiftLeft": "KEY_LEFTSHIFT", "ShiftRight": "KEY_RIGHTSHIFT",
    "ControlLeft": "KEY_LEFTCTRL", "ControlRight": "KEY_RIGHTCTRL",
    "AltLeft": "KEY_LEFTALT", "AltRight": "KEY_RIGHTALT",
    "MetaLeft": "KEY_LEFTMETA", "MetaRight": "KEY_RIGHTMETA",
    "ArrowUp": "KEY_UP", "ArrowDown": "KEY_DOWN", "ArrowLeft": "KEY_LEFT", "ArrowRight": "KEY_RIGHT",
    "Backquote": "KEY_GRAVE", "Minus": "KEY_MINUS", "Equal": "KEY_EQUAL",
    "BracketLeft": "KEY_LEFTBRACE", "BracketRight": "KEY_RIGHTBRACE",
    "Semicolon": "KEY_SEMICOLON", "Quote": "KEY_APOSTROPHE", "Backslash": "KEY_BACKSLASH",
    "Comma": "KEY_COMMA", "Period": "KEY_PERIOD", "Slash": "KEY_SLASH",
}


def browser_code_to_evdev_name(code: str) -> Optional[str]:
    """Translate a browser KeyboardEvent.code into a Linux evdev KEY_* name (or None)."""
    if not code:
        return None
    if len(code) == 4 and code.startswith("Key") and code[3].isalpha():
        return "KEY_" + code[3].upper()
    if len(code) == 6 and code.startswith("Digit") and code[5].isdigit():
        return "KEY_" + code[5]
    if code.startswith("F") and code[1:].isdigit() and 1 <= int(code[1:]) <= 12:
        return "KEY_F" + code[1:]
    return BROWSER_TO_EVDEV_KEY.get(code)


class LinuxUInputBackend(BaseInputBackend):
    """Bazzite Linux / Wayland & X11 native input via /dev/uinput (2x Xbox 360 gamepads + KB/Mouse)."""

    name = "linux (/dev/uinput)"

    def __init__(self) -> None:
        super().__init__()
        import evdev  # type: ignore
        from evdev import AbsInfo, UInput, ecodes  # type: ignore

        self._ecodes = ecodes
        self._pads: Dict[int, Any] = {}

        # Create 2 distinct virtual Xbox 360 controllers (recognized natively by Steam/Proton/Bazzite)
        pad_caps = {
            ecodes.EV_KEY: [
                ecodes.BTN_SOUTH, ecodes.BTN_EAST, ecodes.BTN_WEST, ecodes.BTN_NORTH,
                ecodes.BTN_TL, ecodes.BTN_TR, ecodes.BTN_SELECT, ecodes.BTN_START,
                ecodes.BTN_THUMBL, ecodes.BTN_THUMBR,
            ],
            ecodes.EV_ABS: [
                (ecodes.ABS_X, AbsInfo(0, -32768, 32767, 16, 128, 0)),
                (ecodes.ABS_Y, AbsInfo(0, -32768, 32767, 16, 128, 0)),
                (ecodes.ABS_RX, AbsInfo(0, -32768, 32767, 16, 128, 0)),
                (ecodes.ABS_RY, AbsInfo(0, -32768, 32767, 16, 128, 0)),
                (ecodes.ABS_Z, AbsInfo(0, 0, 255, 0, 0, 0)),
                (ecodes.ABS_RZ, AbsInfo(0, 0, 255, 0, 0, 0)),
                (ecodes.ABS_HAT0X, AbsInfo(0, -1, 1, 0, 0, 0)),
                (ecodes.ABS_HAT0Y, AbsInfo(0, -1, 1, 0, 0, 0)),
            ],
        }
        for slot in range(1, MAX_PLAYERS + 1):
            self._pads[slot] = UInput(
                pad_caps,
                name=f"CouchStream Xbox 360 Pad {slot}",
                vendor=0x045E,
                product=0x028E,
                version=0x0110,
            )

        # Virtual Keyboard + Relative Mouse (codes 1-127 cover every standard key incl. Meta keys)
        self._kb_mouse = UInput(
            {
                ecodes.EV_KEY: list(range(1, 128)) + [ecodes.BTN_LEFT, ecodes.BTN_RIGHT, ecodes.BTN_MIDDLE],
                ecodes.EV_REL: [ecodes.REL_X, ecodes.REL_Y, ecodes.REL_WHEEL],
            },
            name="CouchStream Virtual KB+Mouse",
        )

    def apply_gamepad(self, slot: int, state: GamepadState) -> None:
        super().apply_gamepad(slot, state)
        pad = self._pads.get(slot)
        if pad is None:
            return
        ec = self._ecodes
        for mask, code in [
            (BTN_A, ec.BTN_SOUTH), (BTN_B, ec.BTN_EAST), (BTN_X, ec.BTN_WEST), (BTN_Y, ec.BTN_NORTH),
            (BTN_LB, ec.BTN_TL), (BTN_RB, ec.BTN_TR), (BTN_BACK, ec.BTN_SELECT), (BTN_START, ec.BTN_START),
            (BTN_L3, ec.BTN_THUMBL), (BTN_R3, ec.BTN_THUMBR),
        ]:
            pad.write(ec.EV_KEY, code, 1 if (state.buttons & mask) else 0)
        pad.write(ec.EV_ABS, ec.ABS_X, int(max(-1.0, min(1.0, state.lx)) * 32767))
        pad.write(ec.EV_ABS, ec.ABS_Y, int(max(-1.0, min(1.0, state.ly)) * 32767))
        pad.write(ec.EV_ABS, ec.ABS_RX, int(max(-1.0, min(1.0, state.rx)) * 32767))
        pad.write(ec.EV_ABS, ec.ABS_RY, int(max(-1.0, min(1.0, state.ry)) * 32767))
        pad.write(ec.EV_ABS, ec.ABS_Z, int(max(0.0, min(1.0, state.lt)) * 255))
        pad.write(ec.EV_ABS, ec.ABS_RZ, int(max(0.0, min(1.0, state.rt)) * 255))
        hat_x = (1 if (state.buttons & BTN_DPAD_RIGHT) else 0) - (1 if (state.buttons & BTN_DPAD_LEFT) else 0)
        hat_y = (1 if (state.buttons & BTN_DPAD_DOWN) else 0) - (1 if (state.buttons & BTN_DPAD_UP) else 0)
        pad.write(ec.EV_ABS, ec.ABS_HAT0X, hat_x)
        pad.write(ec.EV_ABS, ec.ABS_HAT0Y, hat_y)
        pad.syn()

    def apply_key(self, code: str, down: bool) -> None:
        super().apply_key(code, down)
        key_name = browser_code_to_evdev_name(code)
        if not key_name:
            return
        key_code = self._ecodes.ecodes.get(key_name)
        if key_code is not None:
            self._kb_mouse.write(self._ecodes.EV_KEY, key_code, 1 if down else 0)
            self._kb_mouse.syn()

    def apply_mouse_move(self, dx: int, dy: int) -> None:
        super().apply_mouse_move(dx, dy)
        ec = self._ecodes
        self._kb_mouse.write(ec.EV_REL, ec.REL_X, int(dx))
        self._kb_mouse.write(ec.EV_REL, ec.REL_Y, int(dy))
        self._kb_mouse.syn()

    def apply_mouse_button(self, button: int, down: bool) -> None:
        super().apply_mouse_button(button, down)
        ec = self._ecodes
        bmap = {0: ec.BTN_LEFT, 1: ec.BTN_MIDDLE, 2: ec.BTN_RIGHT}
        code = bmap.get(button)
        if code is not None:
            self._kb_mouse.write(ec.EV_KEY, code, 1 if down else 0)
            self._kb_mouse.syn()

    def apply_mouse_wheel(self, delta_y: int) -> None:
        super().apply_mouse_wheel(delta_y)
        ec = self._ecodes
        step = -1 if delta_y > 0 else (1 if delta_y < 0 else 0)
        if step:
            self._kb_mouse.write(ec.EV_REL, ec.REL_WHEEL, step)
            self._kb_mouse.syn()

    def close(self) -> None:
        for pad in self._pads.values():
            try:
                pad.close()
            except Exception:
                pass
        try:
            self._kb_mouse.close()
        except Exception:
            pass


def create_input_backend(force_mock: bool = False) -> BaseInputBackend:
    """Auto-select the appropriate OS virtual input driver, falling back safely to mock."""
    if force_mock:
        return BaseInputBackend()
    system = platform.system().lower()
    if system == "windows":
        try:
            return WindowsInputBackend()
        except Exception as exc:
            logger.warning("WindowsInputBackend init failed (%s), using mock.", exc)
    elif system == "linux":
        try:
            return LinuxUInputBackend()
        except Exception as exc:
            logger.warning("LinuxUInputBackend init failed (%s — run setup_bazzite.sh for /dev/uinput), using mock.", exc)
    return BaseInputBackend()


@dataclass
class PlayerSlot:
    slot: int
    token: Optional[str] = None
    player_name: str = ""
    connected: bool = False


class TwoPlayerInputRouter:
    """
    Manages Player 1 and Player 2 slot allocation and dispatches DataChannel input events.
    - Supports 1 local + 1 remote friend (remote picks Slot 2).
    - Supports 2 simultaneous remote clients (Slot 1 & Slot 2).
    - Supports 1 remote client sending 2 local controllers (pad_index 0 -> Slot 1, pad_index 1 -> Slot 2).
    """

    def __init__(self, backend: BaseInputBackend):
        self.backend = backend
        self.slots: Dict[int, PlayerSlot] = {
            s: PlayerSlot(slot=s) for s in range(1, MAX_PLAYERS + 1)
        }

    def assign_slot(
        self, token: str, player_name: str, preferred_slot: Optional[int] = None
    ) -> Optional[int]:
        # Reuse existing slot if same token reconnects
        for s, info in self.slots.items():
            if info.token == token:
                info.connected = True
                return s

        if preferred_slot in self.slots and not self.slots[preferred_slot].connected:
            info = self.slots[preferred_slot]
            info.token = token
            info.player_name = player_name
            info.connected = True
            return preferred_slot

        for s in sorted(self.slots):
            info = self.slots[s]
            if not info.connected:
                info.token = token
                info.player_name = player_name
                info.connected = True
                return s
        return None

    def release_token(self, token: str) -> None:
        for s, info in self.slots.items():
            if info.token == token:
                info.token = None
                info.player_name = ""
                info.connected = False
                self.backend.release_slot(s)

    def handle_packet(self, assigned_slot: int, msg: Dict[str, Any]) -> None:
        kind = msg.get("t")
        if kind == "gp":
            # Allow a single client with 2 physical controllers to address slot 1 or 2 explicitly
            target_slot = int(msg.get("slot", assigned_slot))
            if target_slot not in self.slots:
                target_slot = assigned_slot
            state = GamepadState(
                buttons=int(msg.get("b", 0)),
                lx=float(msg.get("lx", 0.0)),
                ly=float(msg.get("ly", 0.0)),
                rx=float(msg.get("rx", 0.0)),
                ry=float(msg.get("ry", 0.0)),
                lt=float(msg.get("lt", 0.0)),
                rt=float(msg.get("rt", 0.0)),
            )
            self.backend.apply_gamepad(target_slot, state)
        elif kind == "key":
            self.backend.apply_key(str(msg.get("c", "")), bool(msg.get("d", False)))
        elif kind == "mm":
            self.backend.apply_mouse_move(int(msg.get("dx", 0)), int(msg.get("dy", 0)))
        elif kind == "mb":
            self.backend.apply_mouse_button(int(msg.get("b", 0)), bool(msg.get("d", False)))
        elif kind == "mw":
            self.backend.apply_mouse_wheel(int(msg.get("dy", 0)))

    def status_list(self) -> List[Dict[str, Any]]:
        return [
            {
                "slot": s,
                "connected": info.connected,
                "player_name": info.player_name or ("Empty" if not info.connected else f"Player {s}"),
            }
            for s, info in self.slots.items()
        ]
