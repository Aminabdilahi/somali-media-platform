"""Physical key codes (``KeyboardEvent.code``) → Windows virtual keys and X11 keysyms.

The viewer sends *physical* keys (which key position was pressed, independent of
layout). The controlled computer then produces whatever character its own keyboard
layout gives for that key, so Shift/AltGr combinations work as on a local keyboard.
Only keys in this table are accepted from the remote side.
"""

from __future__ import annotations

# code -> (Windows virtual-key code, X11 keysym name)
KEYS: dict[str, tuple[int, str]] = {}

for _i, _c in enumerate("ABCDEFGHIJKLMNOPQRSTUVWXYZ"):
    KEYS[f"Key{_c}"] = (0x41 + _i, _c.lower())
for _d in range(10):
    KEYS[f"Digit{_d}"] = (0x30 + _d, str(_d))
    KEYS[f"Numpad{_d}"] = (0x60 + _d, f"KP_{_d}")
for _f in range(1, 13):
    KEYS[f"F{_f}"] = (0x6F + _f, f"F{_f}")

KEYS.update({
    "Enter": (0x0D, "Return"), "NumpadEnter": (0x0D, "KP_Enter"), "Escape": (0x1B, "Escape"),
    "Backspace": (0x08, "BackSpace"), "Tab": (0x09, "Tab"), "Space": (0x20, "space"),
    "Minus": (0xBD, "minus"), "Equal": (0xBB, "equal"), "BracketLeft": (0xDB, "bracketleft"),
    "BracketRight": (0xDD, "bracketright"), "Backslash": (0xDC, "backslash"), "Semicolon": (0xBA, "semicolon"),
    "Quote": (0xDE, "apostrophe"), "Backquote": (0xC0, "grave"), "Comma": (0xBC, "comma"),
    "Period": (0xBE, "period"), "Slash": (0xBF, "slash"), "IntlBackslash": (0xE2, "less"),
    "CapsLock": (0x14, "Caps_Lock"), "ShiftLeft": (0xA0, "Shift_L"), "ShiftRight": (0xA1, "Shift_R"),
    "ControlLeft": (0xA2, "Control_L"), "ControlRight": (0xA3, "Control_R"), "AltLeft": (0xA4, "Alt_L"),
    "AltRight": (0xA5, "ISO_Level3_Shift"), "MetaLeft": (0x5B, "Super_L"), "MetaRight": (0x5C, "Super_R"),
    "ContextMenu": (0x5D, "Menu"), "Insert": (0x2D, "Insert"), "Delete": (0x2E, "Delete"),
    "Home": (0x24, "Home"), "End": (0x23, "End"), "PageUp": (0x21, "Prior"), "PageDown": (0x22, "Next"),
    "ArrowUp": (0x26, "Up"), "ArrowDown": (0x28, "Down"), "ArrowLeft": (0x25, "Left"), "ArrowRight": (0x27, "Right"),
    "NumLock": (0x90, "Num_Lock"), "NumpadAdd": (0x6B, "KP_Add"), "NumpadSubtract": (0x6D, "KP_Subtract"),
    "NumpadMultiply": (0x6A, "KP_Multiply"), "NumpadDivide": (0x6F, "KP_Divide"),
    "NumpadDecimal": (0x6E, "KP_Decimal"), "PrintScreen": (0x2C, "Print"), "ScrollLock": (0x91, "Scroll_Lock"),
    "Pause": (0x13, "Pause"),
})

# Windows keys that need KEYEVENTF_EXTENDEDKEY.
WIN_EXTENDED = {0x2D, 0x2E, 0x24, 0x23, 0x21, 0x22, 0x26, 0x28, 0x25, 0x27, 0x6F, 0x90, 0xA3, 0xA5, 0x5B, 0x5C,
                0x5D, 0x2C}

MODIFIER_CODES = {"ShiftLeft", "ShiftRight", "ControlLeft", "ControlRight", "AltLeft", "AltRight", "MetaLeft",
                  "MetaRight"}


def is_known(code: str) -> bool:
    return code in KEYS
