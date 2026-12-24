"""Razer 90-byte USB feature report format. Port of USBHIDProtocol.swift."""

REPORT_LENGTH = 90
STATUS_OK = 0x02


def crc(report):
    value = 0
    for byte in report[2:88]:
        value ^= byte
    return value


def create_report(txn, class_id, cmd_id, size, args=()):
    report = bytearray(REPORT_LENGTH)
    report[1] = txn
    report[5] = size
    report[6] = class_id
    report[7] = cmd_id
    payload = bytes(args)[:80]
    report[8:8 + len(payload)] = payload
    report[88] = crc(report)
    return bytes(report)


def is_valid_response(response, class_id, cmd_id, txn=None):
    if len(response) < REPORT_LENGTH:
        return False
    if txn is not None and response[1] != txn:
        return False
    if response[6] != class_id or (response[7] & 0x7F) != (cmd_id & 0x7F):
        return False
    return response[88] == crc(response)


def parse_battery_percent(response):
    if len(response) <= 9 or response[0] != STATUS_OK:
        return None
    return int(response[9] / 255 * 100)


def parse_charging(response):
    if len(response) <= 9 or response[0] != STATUS_OK or response[9] > 1:
        return None
    return response[9] == 1


def clean_name(field):
    """A profile name stored on the mouse, limited to printable characters."""
    text = bytes(field).split(b"\0")[0].decode("ascii", "replace")
    return "".join(c for c in text if c.isprintable() and c != "\ufffd").strip() or None


POLL_RATE_TO_RAW = {1000: 1, 500: 2, 125: 8}
RAW_TO_POLL_RATE = {raw: hz for hz, raw in POLL_RATE_TO_RAW.items()}
EXTENDED_POLL_RATE_TO_RAW = {8000: 1, 4000: 2, 2000: 4, 1000: 8, 500: 16, 250: 32, 125: 64}
RAW_TO_EXTENDED_POLL_RATE = {raw: hz for hz, raw in EXTENDED_POLL_RATE_TO_RAW.items()}

# Effect name -> (label, uses primary, uses secondary)
LIGHTING_EFFECTS = {
    "off": ("Off", False, False),
    "static": ("Static", True, False),
    "spectrum": ("Spectrum", False, False),
    "wave": ("Wave", False, False),
    "reactive": ("Reactive", True, False),
    "pulse_random": ("Pulse (Random)", False, False),
    "pulse_single": ("Pulse (Single)", True, False),
    "pulse_dual": ("Pulse (Dual)", True, True),
}


def lighting_effect_args(kind, primary=(0, 255, 0), secondary=(0, 0, 255), wave_direction=1, reactive_speed=2, led=0x01):
    """Port of BLEVendorProtocol.buildScrollLEDEffectArgs."""
    head = [0x01, led]
    primary, secondary = list(primary), list(secondary)
    if kind == "off":
        return head + [0x00, 0x00, 0x00, 0x00]
    if kind == "static":
        return head + [0x01, 0x00, 0x00, 0x01] + primary
    if kind == "spectrum":
        return head + [0x03, 0x00, 0x00, 0x00]
    if kind == "wave":
        return head + [0x04, 2 if wave_direction == 2 else 1, 0x28, 0x00]
    if kind == "reactive":
        return head + [0x05, 0x00, max(1, min(4, reactive_speed)), 0x01] + primary
    if kind == "pulse_random":
        return head + [0x02, 0x00, 0x00, 0x00]
    if kind == "pulse_single":
        return head + [0x02, 0x01, 0x00, 0x01] + primary
    if kind == "pulse_dual":
        return head + [0x02, 0x02, 0x00, 0x02] + primary + secondary
    raise ValueError(f"unknown lighting effect {kind!r}")


def parse_lighting_effect(response):
    """Decode a 0x0F:0x82 read back into the same fields the UI edits, or None if unrecognised."""
    if len(response) <= 20 or response[0] != STATUS_OK or response[6] != 0x0F or response[7] != 0x82:
        return None
    return parse_effect_body(response[10:20])


def parse_effect_body(body):
    """The ten bytes that describe an effect, the same on USB and Bluetooth."""
    if len(body) < 10:
        return None
    kind, mode = body[0], body[1]
    result = {"kind": None, "primary": tuple(body[4:7])}
    if kind == 0x00:
        result["kind"] = "off"
    elif kind == 0x01:
        result["kind"] = "static"
    elif kind == 0x03:
        result["kind"] = "spectrum"
    elif kind == 0x04:
        result.update(kind="wave", wave_direction=2 if mode == 2 else 1)
    elif kind == 0x05:
        result.update(kind="reactive", reactive_speed=max(1, min(4, body[2])))
    elif kind == 0x02:
        result["kind"] = {0: "pulse_random", 1: "pulse_single", 2: "pulse_dual"}.get(mode)
        if mode == 2:
            result["secondary"] = tuple(body[7:10])
    if result["kind"] is None:
        return None
    if not LIGHTING_EFFECTS[result["kind"]][1]:
        del result["primary"]
    return result
