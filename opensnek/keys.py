"""HID keyboard usages and labels, with Linux names for the Mac modifier keys."""

_GROUPS = [
    ("Letters", [(4 + i, chr(65 + i)) for i in range(26)]),
    ("Numbers", [(30 + i, str(i + 1)) for i in range(9)] + [(39, "0")]),
    ("Punctuation", [(45, "-"), (46, "="), (47, "["), (48, "]"), (49, "\\"), (50, "Non-US #"), (51, ";"), (52, "'"),
                     (53, "`"), (54, ","), (55, "."), (56, "/"), (100, "Non-US \\")]),
    ("Editing", [(40, "Enter"), (41, "Escape"), (42, "Backspace"), (43, "Tab"), (44, "Space"), (57, "Caps Lock")]),
    ("Navigation", [(70, "Print Screen"), (71, "Scroll Lock"), (72, "Pause"), (73, "Insert"), (74, "Home"),
                    (75, "Page Up"), (76, "Delete"), (77, "End"), (78, "Page Down"), (79, "Right Arrow"),
                    (80, "Left Arrow"), (81, "Down Arrow"), (82, "Up Arrow")]),
    ("Function Keys", [(57 + n, f"F{n}") for n in range(1, 13)] + [(91 + n, f"F{n}") for n in range(13, 25)]),
    ("Keypad", [(83, "Num Lock"), (84, "Keypad /"), (85, "Keypad *"), (86, "Keypad -"), (87, "Keypad +"),
                (88, "Keypad Enter")] + [(88 + n, f"Keypad {n}") for n in range(1, 10)]
     + [(98, "Keypad 0"), (99, "Keypad ."), (103, "Keypad =")]),
    ("Modifiers", [(224, "Left Ctrl"), (225, "Left Shift"), (226, "Left Alt"), (227, "Left Super"),
                   (228, "Right Ctrl"), (229, "Right Shift"), (230, "Right Alt"), (231, "Right Super")]),
    ("System", [(101, "Menu")]),
]
KEY_OPTIONS = [(code, label) for _, options in _GROUPS for code, label in options]
KEY_LABELS = dict(KEY_OPTIONS)
MODIFIERS = [(0x01, "Ctrl"), (0x02, "Shift"), (0x04, "Alt"), (0x08, "Super"),
             (0x10, "Right Ctrl"), (0x20, "Right Shift"), (0x40, "Right Alt"), (0x80, "Right Super")]

# Linux evdev keycode -> HID usage. GTK hardware keycodes are evdev + 8 on both X11 and Wayland, so
# recording a key gives its physical position, independent of the keyboard layout.
_EVDEV = {
    1: 41, 12: 45, 13: 46, 14: 42, 15: 43, 26: 47, 27: 48, 28: 40, 29: 224, 39: 51, 40: 52, 41: 53, 42: 225, 43: 49,
    51: 54, 52: 55, 53: 56, 54: 229, 55: 85, 56: 226, 57: 44, 58: 57, 69: 83, 70: 71, 74: 86, 78: 87, 86: 100,
    87: 68, 88: 69, 96: 88, 97: 228, 98: 84, 99: 70, 100: 230, 102: 74, 103: 82, 104: 75, 105: 80, 106: 79, 107: 77,
    108: 81, 109: 78, 110: 73, 111: 76, 117: 103, 119: 72, 125: 227, 126: 231, 127: 101,
    71: 95, 72: 96, 73: 97, 75: 92, 76: 93, 77: 94, 79: 89, 80: 90, 81: 91, 82: 98, 83: 99,
}
_EVDEV.update({code: 30 + i for i, code in enumerate(range(2, 12))})
for _start, _row in ((16, "QWERTYUIOP"), (30, "ASDFGHJKL"), (44, "ZXCVBNM")):
    _EVDEV.update({_start + i: 4 + ord(c) - 65 for i, c in enumerate(_row)})
_EVDEV.update({59 + i: 58 + i for i in range(10)})
_EVDEV.update({183 + i: 104 + i for i in range(12)})


def hid_from_gtk_keycode(keycode):
    return _EVDEV.get(keycode - 8)


def describe(hid_key, modifiers):
    parts = [label for bit, label in MODIFIERS if modifiers & bit]
    return " + ".join(parts + [KEY_LABELS.get(hid_key, f"HID 0x{hid_key:02X}")])
