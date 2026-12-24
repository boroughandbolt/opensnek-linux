"""Button binding encode/decode. Port of ButtonBindingSupport.swift."""

from dataclasses import dataclass, replace

DEFAULT_TURBO_RATE = 0x8E
DEFAULT_CLUTCH_DPI = 400
TILT_RATE = 0x14

# kind -> (label, menu group, icon, supports turbo)
KINDS = {
    "keyboard_simple": ("Keyboard Key", "Keyboard", None, True),
    "left_click": ("Left Click", "Clicks", "left-button", True),
    "right_click": ("Right Click", "Clicks", "right-button", True),
    "middle_click": ("Middle Click", "Clicks", "wheel-press", True),
    "scroll_up": ("Scroll Up", "Wheel", "wheel-up", True),
    "scroll_down": ("Scroll Down", "Wheel", "wheel-down", True),
    "scroll_left": ("Scroll Left", "Wheel", "wheel-left", True),
    "scroll_right": ("Scroll Right", "Wheel", "wheel-right", True),
    "mouse_back": ("Mouse Back", "Navigation", "thumb-rear", True),
    "mouse_forward": ("Mouse Forward", "Navigation", "thumb-front", True),
    "dpi_cycle": ("DPI Cycle", "Sensitivity", "top-center", False),
    "dpi_clutch": ("DPI Clutch", "Sensitivity", "thumb-trigger", False),
    "default": ("Default", "Device", None, False),
    "clear_layer": ("Disabled", "Device", None, False),
}

MOUSE_BUTTON_IDS = {
    "left_click": 0x01, "right_click": 0x02, "middle_click": 0x03, "mouse_back": 0x04, "mouse_forward": 0x05,
    "scroll_up": 0x09, "scroll_down": 0x0A, "scroll_left": 0x68, "scroll_right": 0x69,
}
KIND_BY_BUTTON_ID = {value: kind for kind, value in MOUSE_BUTTON_IDS.items()}

NAGA_PANEL_KEYS = dict(zip([*range(64, 76), *range(80, 86)], [*range(0x1E, 0x28), 0x2D, 0x2E, *range(0x1E, 0x24)]))


def _block(*data):
    return bytes(data).ljust(7, b"\0")


NOTHING = bytes(7)
DPI_CYCLE = _block(0x06, 0x01, 0x06)


def _clutch(dpi, length=5):
    return bytes([0x06, length, 0x05, dpi >> 8, dpi & 0xFF, dpi >> 8, dpi & 0xFF])


def _repeating(button, rate, length=3):
    return _block(0x0E, length, button, rate >> 8, rate & 0xFF)


def _tilt_id(profile, kind):
    ids = (0x09, 0x0A) if profile.key == "naga_pro" else (0x68, 0x69)
    return ids[kind == "scroll_right"]


def supports_clutch(profile):
    return profile.is_v3_family or profile.key == "basilisk_mobile"


def default_block(slot, profile):
    """What the factory put on a button, or None where that is not known. Port of defaultUSBFunctionBlock."""
    key = profile.key
    native = {}
    if profile.is_v4_family:
        native = {14: (0x07, 0x01, 0x04), 57: (0x0C, 0x01, 0x39), 128: (0x00, 0x01, 0x00)}
    elif key == "basilisk_mobile":
        native = {128: (0x00, 0x01, 0x00)}
    elif key == "basilisk_v3_x_hyperspeed":
        native = {57: (0x0C, 0x01, 0x39)}
    elif profile.is_naga:
        native = {14: (0x07, 0x01, 0x04)}
        if key != "naga_v2_pro":
            native.update({11: (0x06, 0x01, 0x01), 12: (0x06, 0x01, 0x02)})
        if key == "naga_v3_pro":
            native.update({57: (0x0C, 0x01, 0x39), 106: (0x12, 0x01, 0x01), 128: (0x00, 0x01, 0x00)})
    if slot in native:
        return _block(*native[slot])
    if slot == 15 and profile.is_v3_family:
        return _clutch(DEFAULT_CLUTCH_DPI, length=5 if key == "basilisk_v3_pro" else 1)
    if slot in (52, 53):
        button = _tilt_id(profile, "scroll_left" if slot == 52 else "scroll_right")
        if profile.is_v3_family:
            return _repeating(button, TILT_RATE)
        if key == "naga_pro":
            return _repeating(button, DEFAULT_TURBO_RATE)
        if profile.is_naga or profile.is_v4_family or key == "basilisk_mobile":
            return _repeating(button, TILT_RATE, length=1)
        return None
    if slot == 96:
        if key in ("basilisk_v3", "basilisk_v3_35k"):
            return _block(0x04, 0x02, 0x0F, 0x7B)
        if profile.is_v4_family or key in ("basilisk_mobile", "naga_v2_hyperspeed", "naga_v3_pro"):
            return None
        return DPI_CYCLE
    if profile.is_naga and slot in NAGA_PANEL_KEYS:
        return _block(0x02, 0x01, 0x00, NAGA_PANEL_KEYS[slot])
    return _block(0x01, 0x01, slot) if slot in (1, 2, 3, 4, 5, 9, 10) else None


def _default_as_action(slot, profile):
    """The remappable action that does the same as the factory setting, where there is one."""
    if profile.is_v3_family and slot in (15, 52, 53):
        return Binding({15: "dpi_clutch", 52: "scroll_left", 53: "scroll_right"}[slot])
    return Binding("dpi_cycle") if slot == 96 and default_block(96, profile) else None


def available_kinds(slot, profile):
    return [kind for kind in KINDS
            if (kind != "dpi_clutch" or supports_clutch(profile)) and (kind != "default" or default_block(slot, profile))]


@dataclass(frozen=True)
class Binding:
    kind: str = "default"
    hid_key: int = 4
    modifiers: int = 0
    turbo: bool = False
    turbo_rate: int = DEFAULT_TURBO_RATE
    clutch_dpi: int = DEFAULT_CLUTCH_DPI

    @property
    def supports_turbo(self):
        return KINDS[self.kind][3]

    def normalized(self):
        """Drop fields the kind does not use, so equal actions compare equal."""
        result = self
        if self.kind != "keyboard_simple":
            result = replace(result, hid_key=4, modifiers=0)
        if not self.supports_turbo or not self.turbo:
            result = replace(result, turbo=False, turbo_rate=DEFAULT_TURBO_RATE)
        if self.kind != "dpi_clutch":
            result = replace(result, clutch_dpi=DEFAULT_CLUTCH_DPI)
        return result


def clamp_turbo(rate):
    return max(1, min(255, int(rate)))


def turbo_to_presses(rate):
    return max(1, min(20, int(20 - (clamp_turbo(rate) - 1) * 19 / 254 + 0.5)))


def presses_to_turbo(presses):
    presses = max(1, min(20, int(presses)))
    return clamp_turbo(int(1 + (20 - presses) * 254 / 19 + 0.5))


def _keyboard_wire(hid_key, modifiers):
    # A modifier bound on its own is written as its modifier bit with an empty key.
    if 0xE0 <= hid_key <= 0xE7:
        return (modifiers | (1 << (hid_key - 0xE0))) & 0xFF, 0
    return modifiers & 0xFF, hid_key & 0xFF


def _keyboard_unwire(modifiers, key):
    if key == 0 and modifiers:
        lowest = (modifiers & -modifiers).bit_length() - 1
        return 0xE0 + lowest, modifiers & ~(1 << lowest)
    return max(4, min(231, key)), modifiers


def encode(slot, binding, profile):
    """Binding -> 7-byte function block. Port of usbFunctionBlockForWrite."""
    if binding.kind == "default":
        block = default_block(slot, profile)
        if block is None:
            raise ValueError(f"the factory setting of slot {slot} is not known")
        action = _default_as_action(slot, profile)
        return encode(slot, action, profile) if action else block
    kind, rate = binding.kind, clamp_turbo(binding.turbo_rate)
    if kind == "dpi_cycle":
        return DPI_CYCLE
    if kind == "dpi_clutch":
        return _clutch(profile.clamp_dpi(binding.clutch_dpi))
    if kind == "clear_layer":
        return NOTHING
    if kind == "keyboard_simple":
        modifiers, key = _keyboard_wire(binding.hid_key, binding.modifiers)
        if binding.turbo:
            return _block(0x0D, 0x04, modifiers, key, rate >> 8, rate & 0xFF)
        return _block(0x02, 0x02, modifiers, key)
    if kind in ("scroll_left", "scroll_right") and (profile.is_v3_family or profile.is_naga or profile.is_v4_family or profile.key == "basilisk_mobile"):
        return _repeating(_tilt_id(profile, kind), rate if binding.turbo else DEFAULT_TURBO_RATE if profile.key == "naga_pro" else TILT_RATE)
    button = MOUSE_BUTTON_IDS[kind]
    return _repeating(button, rate) if binding.turbo else _block(0x01, 0x01, button)


def decode(slot, block, profile):
    """7-byte function block -> Binding, or None when the action is not one OpenSnek knows."""
    if block is None or len(block) != 7:
        return None
    block = bytes(block)
    factory = default_block(slot, profile)
    if factory:
        same = {factory, encode(slot, Binding(), profile)}
        if profile.is_v3_family and slot in (52, 53):
            same.add(_repeating(0x68 if slot == 52 else 0x69, TILT_RATE, length=1))
        if block in same:
            return Binding()
    cls, length = block[0], min(5, block[1])
    data = block[2:2 + length]
    if cls == 0x00:
        return Binding("clear_layer") if block == NOTHING else None
    if cls == 0x04:
        return Binding("dpi_cycle") if slot == 96 and block == _block(0x04, 0x02, 0x0F, 0x7B) else None
    if cls == 0x06:
        if block == DPI_CYCLE:
            return Binding("dpi_cycle")
        if supports_clutch(profile) and block[1:3] == b"\x05\x05" and block[3:5] == block[5:7]:
            return Binding("dpi_clutch", clutch_dpi=profile.clamp_dpi(block[3] << 8 | block[4]))
        return None
    if cls == 0x01:
        kind = KIND_BY_BUTTON_ID.get(data[0]) if data else None
        return Binding(kind) if kind else None
    if cls == 0x02 and data:
        key, modifiers = _keyboard_unwire(data[0], data[1] if len(data) >= 2 else block[3])
        return Binding("keyboard_simple", key, modifiers)
    if cls == 0x0D and len(data) >= 4:
        key, modifiers = _keyboard_unwire(data[0], data[1])
        return Binding("keyboard_simple", key, modifiers, True, clamp_turbo(data[2] << 8 | data[3]))
    if cls == 0x0E and data:
        kind = KIND_BY_BUTTON_ID.get(data[0])
        if profile.key == "naga_pro" and data[0] in (0x09, 0x0A):
            kind = "scroll_left" if data[0] == 0x09 else "scroll_right"
        if kind is None:
            return None
        if len(data) < 3:
            return Binding(kind)
        return Binding(kind, turbo=True, turbo_rate=clamp_turbo(data[1] << 8 | data[2]))
    return None


def extract_block(response, layer, slot, profile):
    """Pull the function block out of a 0x02:0x8C reply. Some mice put a layer flag before it."""
    if len(response) < 18 or response[8] != layer or response[9] != slot:
        return None
    plain, after_flag = bytes(response[10:17]), bytes(response[11:18])
    if profile.key == "basilisk_v3_x_hyperspeed" and response[5] in (0x09, 0x0A):
        return plain if response[5] == 0x09 else after_flag
    if profile.key == "naga_pro" or profile.is_v3_family:
        return after_flag
    candidates = ([after_flag] if response[10] == 0 else []) + [plain]
    factory = default_block(slot, profile)
    if factory in candidates:
        return factory
    return next((block for block in candidates if decode(slot, block, profile)), candidates[0])
