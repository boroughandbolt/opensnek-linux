"""Pretend devices that answer real protocol reports.

Used by the tests and by `opensnek --demo`, so the app can be tried without touching a mouse."""

from dataclasses import dataclass

from . import protocol
from .bindings import default_block
from .bluetooth import STATUS_OK, BluetoothMouse
from .device import Mouse
from .onboard import DEFAULT_OWNER
from .profiles import ALL_PROFILES, BASILISK_V3_X, BLUETOOTH_PROFILES, USB_PROFILES

DEMO_DPI = (800, 1600, 3200, 3200, 3200)
UNKNOWN_ACTION = bytes([0x12, 1, 1, 0, 0, 0, 0])


@dataclass(frozen=True)
class DemoDevice:
    product_id: int = BASILISK_V3_X.product_id
    connection: str = "USB"
    event_paths = ()

    @property
    def profile(self):
        return (USB_PROFILES if self.connection == "USB" else BLUETOOTH_PROFILES).get(self.product_id)

    @property
    def name(self):
        return self.profile.name if self.profile else f"Razer device {self.product_id:04X}"


DEMO_DEVICE = DemoDevice()
DEMO_DEVICES = [DemoDevice(p.product_id, "Bluetooth" if p.bluetooth else "USB") for p in ALL_PROFILES]


def open_demo(device, simulators={}):
    """The mouse behind a demo device. It keeps its settings while the app is open."""
    if device not in simulators:
        simulators[device] = (SimulatedBluetooth if device.profile.bluetooth else SimulatedTransport)(device.profile)
    return (BluetoothMouse if device.profile.bluetooth else Mouse)(device.profile, simulators[device])


def _factory_buttons(profile, layers):
    return {(layer, b.slot): default_block(b.slot, profile) or UNKNOWN_ACTION for layer in layers for b in profile.buttons}


def _description(number):
    name = "Default" if number == 1 else f"Game {number}"
    return (bytes([number] * 16) + name.encode().ljust(100, b"\0") + DEFAULT_OWNER).ljust(250, b"\0")


class SimulatedTransport:
    """A device on USB. Layer 0 is what is live, the others are the profiles stored on the mouse."""

    def __init__(self, profile=BASILISK_V3_X):
        self.profile = profile
        self.asleep = False
        self.reject = set()  # (class, command) pairs answered with a failure status
        self.log = []
        self.live = (1600, 1600)
        self.active = 1
        self.multi = profile.onboard_profiles > 1
        self.layers = [0, 1, 2, 3] if self.multi else [0, 1]
        self.descriptions = {n: _description(n) for n in self.layers[1:]}
        self.frame = None    # colours of an animation, until something else sets the lighting
        rows = b"".join(bytes([i + 1, d >> 8, d & 0xFF, d >> 8, d & 0xFF, 0, 0xA0 + i if profile.is_v4_family else 0]) for i, d in enumerate(DEMO_DPI))
        count = 5 if profile.is_v4_family or self.multi else 3
        self.tables = {layer: bytes([layer, 2, count]) + rows for layer in self.layers}
        self.buttons = _factory_buttons(profile, self.layers)
        self.leds = {(layer, led): 191 for layer in self.layers for led in range(0x12)}
        self.effects = {(layer, led): bytes([1, 0, 0, 1, 0x5B, 0xEB, 0x7E, 0, 0, 0]) for layer in self.layers for led in range(0x12)}
        self.registers = {(0x07, 0x03): bytes([0x01, 0x2C]), (0x07, 0x01): bytes([0x26])}
        self.wheel = {(layer, c): 0 for layer in self.layers for c in (0x14, 0x16, 0x17)}
        self.registers[{"standard": (0, 0x05), "extended": (0, 0x40), "profile_scoped": (0, 0x0E)}[profile.poll_protocol]] = {
            "standard": bytes([1]), "extended": bytes([0, 8]), "profile_scoped": bytes([1, 1])}[profile.poll_protocol]

    def close(self):
        pass

    def exchange(self, report, attempts, delay):
        assert len(report) == protocol.REPORT_LENGTH and report[88] == protocol.crc(report)
        cls, cmd, size, args = report[6], report[7], report[5], report[8:88]
        self.log.append((cls, cmd, bytes(args[:size])))
        if self.asleep:
            return None
        payload = None if (cls, cmd) in self.reject else self._handle(cls, cmd, args, size)
        response = bytearray(protocol.create_report(report[1], cls, cmd, len(payload or b""), payload or b""))
        response[0] = 0x05 if payload is None else protocol.STATUS_OK
        return bytes(response)

    def _stored(self, layer):
        """Mice without stored profiles have one table, whichever layer is asked for."""
        return layer if self.multi else 1

    def _handle(self, cls, cmd, args, size):
        p, key, layer = self.profile, (cls, cmd), self._stored(args[0])
        if cls == 0x04 and not p.dpi or cls == 0x07 and not p.power or cls == 0x02 and not (p.buttons if cmd & 0x7F == 0x0C else p.scroll):
            return None
        if self.multi and cls in (0x02, 0x04, 0x0F) and cmd != 0x03 and args[0] not in self.layers:
            return None  # an empty profile
        if key == (0x04, 0x85):
            return bytes([args[0]]) + b"".join(v.to_bytes(2, "big") for v in self.live) + b"\0\0"
        if key == (0x04, 0x05):
            if args[0] == 0:
                self.live = (args[1] << 8 | args[2], args[3] << 8 | args[4])
            return args[:size]
        if key == (0x04, 0x86):
            return bytes([args[0] or 1]) + self.tables[layer][1:]
        if key == (0x04, 0x06):
            self.tables[layer] = bytes(args[:38])
            if p.is_v4_family:
                self.live = self._active_pair(layer)
            return args[:size]
        if key == (0x05, 0x84) and self.multi:
            return bytes([self.active])
        if key == (0x05, 0x81) and self.multi:
            return bytes([p.onboard_profiles, *self.layers[1:]])
        if key in ((0x05, 0x88), (0x05, 0x08)) and args[0] in self.descriptions and args[3:5] == b"\0\xfa":
            offset, text = args[1] << 8 | args[2], self.descriptions[args[0]]
            if cmd == 0x08:
                text = self.descriptions[args[0]] = (text[:offset] + bytes(args[5:80]) + text[offset + 75:])[:250]
            return bytes(args[:5]) + text[offset:offset + 75].ljust(75, b"\0")
        if key == (0x05, 0x02) and self.multi and 2 <= args[0] <= p.onboard_profiles and args[0] not in self.layers:
            self._create(args[0])
            return args[:1]
        if key == (0x05, 0x03) and self.multi and args[0] in self.layers[2:] and args[0] != self.active:
            self.layers.remove(args[0])
            del self.descriptions[args[0]]
            return args[:1]
        if key == (0x05, 0x04) and args[0] in self.layers[1:]:
            self._activate(args[0])
            return args[:1]
        if key == (0x07, 0x80):
            return bytes([0, 220])
        if key == (0x07, 0x84):
            return bytes([0, 0])
        if key == (0x00, 0x82):
            return b"DEMO0000000000".ljust(22, b"\0")
        if key == (0x00, 0x81):
            return bytes([1, 0])
        if key == (0x02, 0x8C):
            block = self.buttons.get((args[0], args[1]))
            return None if block is None else bytes([args[0], args[1], 0]) + block
        if key == (0x02, 0x0C):
            if (args[0], args[1]) not in self.buttons:
                return None
            self.buttons[args[0], args[1]] = bytes(args[3:10])
            return args[:size]
        if key == (0x0F, 0x84):
            return bytes([args[0], args[1], self.leds[args[0], args[1]]])
        if key == (0x0F, 0x04):
            self.leds[args[0], args[1]] = args[2]
            if p.brightness_leds or p.brightness_read_leds:  # one LED number stands for the whole device
                self.leds.update({(args[0], led): args[2] for led in range(0x12)})
            return args[:size]
        led = 0x0A if p.is_v4_family else args[1]
        if key == (0x0F, 0x82):
            return bytes([args[0], led]) + self.effects[args[0], led]
        if key == (0x0F, 0x03) and p.frame_lights and args[:3] == b"\1\0\0" and args[3] < p.frame_lights and size == 5 + 3 * (args[3] + 1):
            self.frame = [tuple(args[i:i + 3]) for i in range(5, size, 3)]
            return args[:size]
        if key == (0x0F, 0x02):
            self.frame = None
            self.effects[args[0], led] = bytes(args[2:size]).ljust(10, b"\0")
            return args[:size]
        if (layer, cmd & 0x7F) in self.wheel and cls == 0x02:
            if not cmd & 0x80:
                self.wheel[layer, cmd] = args[1]
            return bytes([args[0], self.wheel[layer, cmd & 0x7F]])
        base = (cls, cmd & 0x7F)
        if base in self.registers:
            if not cmd & 0x80:
                self.registers[base] = bytes(args[:size])
            return self.registers[base]
        return None

    def _active_pair(self, layer):
        table = self.tables[layer]
        row = 3 + 7 * [table[3 + i * 7] for i in range(5)].index(table[1])
        return table[row + 1] << 8 | table[row + 2], table[row + 3] << 8 | table[row + 4]

    def _create(self, number):
        """A new profile starts with factory settings."""
        self.layers.append(number)
        self.descriptions[number] = bytes(250)
        fresh = SimulatedTransport(self.profile)
        self.tables[number] = bytes([number]) + fresh.tables[1][1:]
        for kept in ("buttons", "leds", "effects", "wheel"):
            getattr(self, kept).update({(number, item): value for (layer, item), value in getattr(fresh, kept).items() if layer == 1})

    def _activate(self, number):
        self.active, self.frame = number, None
        self.tables[0] = self.tables[number]
        self.live = self._active_pair(number)
        for kept in (self.buttons, self.leds, self.effects, self.wheel):
            kept.update({(0, item): value for (layer, item), value in list(kept.items()) if layer == number})


class SimulatedBluetooth:
    """A mouse on Bluetooth."""

    def __init__(self, profile):
        self.profile = profile
        self.asleep = False
        self.reject = set()  # first two key bytes of requests to refuse
        self.log = []
        self.active = 1
        self.multi = profile.onboard_profiles > 1
        self.targets = [1, 2, 3] if self.multi else [1]
        self.descriptions = {n: _description(n) for n in self.targets}
        self.preparing = None
        rows = b"".join(bytes([i + 1, d & 0xFF, d >> 8, d & 0xFF, d >> 8, 0xB0 + i if profile.is_v4_family else 0, 3 if i == 4 else 0]) for i, d in enumerate(DEMO_DPI))
        self.tables = {t: bytes([2, 5 if profile.is_v4_family else 3]) + rows + b"\0" for t in self.targets}
        self.buttons = _factory_buttons(profile, self.targets)
        self.previous = dict(self.buttons)
        self.sleep, self.low_battery = 300, 0x26
        self.leds = {(t, led): 191 for t in self.targets for led in range(0x12)}
        self.effects = {(t, led): bytes([1, 0, 0, 1, 0x7D, 0xE4, 0xFF, 0, 0, 0]) for t in (0, *self.targets) for led in range(0x12)}
        self.frame_color = bytes([4, 0, 0, 0, 0, 0x7D, 0xE4, 0xFF])

    def close(self):
        pass

    def exchange(self, writes, is_complete, timeout=1.0):
        header, payload = writes[0], b"".join(writes[1:])
        assert len(header) == 8 and header[1] == len(payload) and all(len(frame) <= 20 for frame in writes)
        number, key = header[0], tuple(header[4:8])
        self.log.append((key, payload))
        if self.asleep:
            return []
        data = None if key[:2] in self.reject else self._handle(key, payload)
        frames = [bytes([number, len(data or b""), 0, 0, 0, 0, 0, 0x03 if data is None else STATUS_OK])]
        frames += [data[i:i + 20] for i in range(0, len(data or b""), 20)]
        assert is_complete(frames)
        return frames

    def _handle(self, key, payload):
        p, (a, b, target, item) = self.profile, key
        multi = self.multi
        if multi and a in (0x08, 0x0B, 0x10) and target not in (0, *self.targets) and target != self.preparing:
            return None  # an empty profile
        if (a, b) == (0x0B, 0x84) and target in self.tables:
            table = self.tables[target]
            return table[:36] if p.is_v4_family else table[:2 + table[1] * 7]
        if (a, b) == (0x0B, 0x04) and target in self.tables and len(payload) == 38:
            self.tables[target] = payload
            return b""
        if (a, b) == (0x0B, 0x81) and target == 0:
            table = self.tables[self.active]
            row = 2 + 7 * [table[2 + i * 7] for i in range(5)].index(table[0])
            return table[row + 1:row + 5] + b"\0\0"
        if (a, b) == (0x0B, 0x01) and multi and target in self.tables:
            return b""
        if (a, b) == (0x03, 0x82) and multi:
            return bytes([self.active])
        if (a, b) == (0x03, 0x02) and multi and payload[0] in self.targets:
            self.active = payload[0]
            return b""
        if (a, b) == (0x03, 0x80) and multi:
            return bytes(self.targets)
        if (a, b) == (0x03, 0x84) and multi:
            offset = payload[0] | payload[1] << 8
            return payload[:2] + self.descriptions[target][offset:offset + payload[2]] if target in self.targets else None
        if (a, b) == (0x03, 0x04) and target in self.targets and len(payload) == 80 and payload[:2] == b"\xfa\0":
            offset, text = payload[2] | payload[3] << 8, self.descriptions[target]
            self.descriptions[target] = (text[:offset] + payload[4:] + text[offset + 76:])[:250]
            return b""
        if (a, b) == (0x03, 0x06) and multi and 2 <= target <= p.onboard_profiles and target != self.active:
            if target in self.targets:
                self.targets.remove(target)
            self.preparing = target
            return b""
        if (a, b) == (0x01, 0x8C) and target == self.preparing:
            return b"\1"
        if (a, b) == (0x08, 0x07) and target == self.preparing:
            return b""
        if (a, b) == (0x03, 0x05) and target == self.preparing:
            fresh, self.preparing = SimulatedBluetooth(p), None
            self.targets.append(target)
            self.descriptions[target], self.tables[target] = bytes(250), fresh.tables[1]
            for kept in ("buttons", "previous", "leds", "effects"):
                getattr(self, kept).update({(target, i): value for (t, i), value in getattr(fresh, kept).items() if t == 1})
            return b""
        if (a, b) == (0x05, 0x81):
            return bytes([220 if p.key != "orochi_v2" else 86])
        if (a, b) == (0x05, 0x85):
            return b"\0"
        if (a, b) == (0x05, 0x84):
            return self.sleep.to_bytes(2, "little")
        if (a, b) == (0x05, 0x04):
            self.sleep = int.from_bytes(payload, "little")
            return b""
        if (a, b) == (0x05, 0x82) and p.low_battery:
            return bytes([self.low_battery])
        if (a, b) == (0x05, 0x02) and p.low_battery:
            self.low_battery = payload[0]
            return b""
        if (a, b) == (0x10, 0x85) and (target, item) in self.leds:
            return bytes([self.leds[target, item]])
        if (a, b) == (0x10, 0x05) and target in self.targets:
            leds = range(0x12) if item == 0 else (item,)
            self.leds.update({(target, led): payload[0] for led in leds})
            return b""
        if (a, b) == (0x08, 0x05) and multi:
            return b""
        if (a, b) == (0x10, 0x83) and (target, item) in self.effects:
            return self.effects[target, item]
        if (a, b) == (0x10, 0x03) and (target, item) in self.effects and len(payload) == 10:
            self.effects[target, item] = payload
            return b""
        if (a, b) == (0x10, 0x84):
            return self.frame_color
        if (a, b) == (0x10, 0x04) and len(payload) == 8:
            self.frame_color = payload
            return b""
        if (a, b) == (0x08, 0x84):
            block = self.buttons.get((target or self.active, item))
            if block is None:
                return None
            pairs = zip(block, self.previous[target or self.active, item])
            return bytes([item, 0]) + bytes(byte for pair in pairs for byte in pair)
        if (a, b) == (0x08, 0x04) and (target, item) in self.buttons and len(payload) == 10 and payload[:2] == bytes([target, item]):
            self.previous[target, item], self.buttons[target, item] = self.buttons[target, item], payload[3:]
            return b""
        return None
