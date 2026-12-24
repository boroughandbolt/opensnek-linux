"""Mouse commands and state over Bluetooth. Port of BLEVendorProtocol.swift and BridgeClient+Bluetooth.swift.

A request is a header [number, payload length, 0, 0, four key bytes] and then the payload in pieces of at
most 20 bytes. The mouse answers with a header carrying the same number and a status, then its payload."""

import time
from dataclasses import replace

from . import bindings, protocol
from .device import Live, MouseState, Stages, active_index, full_ids
from .onboard import LENGTH, OnboardProfiles
from .profiles import MAX_STAGES
from .transport import CommandRejected, MouseAsleep

FRAME = 20
STATUS_OK = 0x02
STATUSES = (0x02, 0x03, 0x05)


def request_frames(number, key, payload=None):
    payload = bytes(payload or b"")
    pieces = [payload[i:i + FRAME] for i in range(0, len(payload), FRAME)]
    return [bytes([number, len(payload), 0, 0, *key])] + pieces


def find_reply(frames, number):
    """(status, announced length, following frames, rest of the header frame), or None."""
    for i, frame in enumerate(frames):
        if len(frame) >= 8 and frame[0] == number and frame[7] in STATUSES:
            return frame[7], frame[1], b"".join(frames[i + 1:]), frame[8:]
    return None


def is_complete(frames, number):
    """True once nothing more can be coming. Otherwise the transport waits for a short silence."""
    reply = find_reply(frames, number)
    return reply is not None and (reply[0] != STATUS_OK or len(reply[2]) >= reply[1])


def parse_table(blob, profile):
    """DPI table: active id, count, then [id, x lo, x hi, y lo, y hi, 0, marker] per stage."""
    if len(blob) < 7:
        return None
    count = max(1, min(MAX_STAGES, blob[1]))
    ids, pairs, marker = [], [], 0x03
    for i in range(count):
        row = blob[2 + i * 7:9 + i * 7]
        if len(row) < 5:
            break
        ids.append(row[0])
        pairs.append((row[1] | row[2] << 8, row[3] | row[4] << 8))
        if len(row) == 7:
            marker = row[6]
    if not pairs or not all(100 <= value <= profile.max_dpi for pair in pairs for value in pair):
        return None
    pairs += [pairs[-1]] * (count - len(pairs))
    ids = full_ids(ids)
    stages = Stages.of(active_index(blob[0], ids[:count], count), pairs, ids)
    return stages, marker


def build_table(stages, rows, ids, marker):
    """Always five rows; `rows` are the values for the ones not in use."""
    count = len(stages.pairs)
    rows = [stages.pairs[0]] * MAX_STAGES if count == 1 else list(stages.pairs) + list(rows[count:])
    table = bytearray([ids[stages.active], count])
    for i, (stage_id, (x, y)) in enumerate(zip(ids, rows)):
        table += bytes([stage_id, x & 0xFF, x >> 8, y & 0xFF, y >> 8, 0, marker if i == MAX_STAGES - 1 else 0])
    return bytes(table + b"\0")


class BluetoothMouse(OnboardProfiles):
    """Same interface as device.Mouse, for a mouse connected over Bluetooth."""

    def __init__(self, profile, link):
        self.profile, self.transport = profile, link
        self._number = 0x0F     # low numbers are used by the mouse itself right after it connects
        self._rows = None       # all five DPI rows, the marker byte and the raw table last seen
        self._expected = None   # DPI just written; the mouse can still report the old values for a moment
        self._multi = profile.onboard_profiles > 1
        self._zones = profile.is_v4_family or profile.key in ("basilisk_v3_pro", "basilisk_v3_pro_35k", "basilisk_mobile", "naga_v2_pro", "naga_v3_pro")
        self._effects = profile.key in ("naga_v3_pro", "basilisk_mobile")
        self._verifies_buttons = profile.is_v4_family or profile.key == "basilisk_mobile"

    # -- plumbing

    def _request(self, key, payload=None, attempts=1):
        for _ in range(attempts):
            self._number = self._number + 1 if self._number < 0xFF else 0x10
            number = self._number
            reply = find_reply(self.transport.exchange(request_frames(number, key, payload), lambda frames: is_complete(frames, number)), number)
            if reply:
                return reply
        return None

    def _read(self, key, payload=None, attempts=2, least=1):
        reply = self._request(key, payload, attempts)
        if reply is None or reply[0] != STATUS_OK:
            return None
        _, length, following, inline = reply
        data = (following or inline)[:length]
        return data if len(data) >= least else None

    def _write(self, what, key, payload=b""):
        reply = self._request(key, payload)
        if reply is None:
            raise MouseAsleep("The mouse did not answer. Move it to wake it up.")
        if reply[0] != STATUS_OK:
            raise CommandRejected(f"The mouse rejected the new {what}.")

    @staticmethod
    def _verify(what, matches):
        if not matches:
            raise CommandRejected(f"The mouse did not keep the new {what}.")

    # -- onboard profiles

    def get_onboard_active(self):
        if not self._multi:
            return 1
        data = self._read((0x03, 0x82, 0, 0))
        return data[0] if data and 1 <= data[0] <= self.profile.onboard_profiles else None

    def _target(self):
        active = self.get_onboard_active()
        if active is None:
            raise CommandRejected("The mouse did not say which onboard profile is in use, so nothing was changed.")
        return active

    def _slot_list(self):
        data = self._read((0x03, 0x80, 0, 0))
        return None if data is None else sorted({n for n in data if 1 <= n <= self.profile.onboard_profiles})

    def _slot_read(self, number, length):
        """At least this much of a profile's description, or None when a part is missing."""
        text = b""
        for offset in range(0, length, 76):
            size = min(76, LENGTH - offset)
            data = self._read((0x03, 0x84, number, 0), bytes([offset, 0, size, 0]), least=2)
            if not data or (data[0] | data[1] << 8) != offset:
                return None
            text += data[2:2 + size].ljust(size, b"\0")
        return text

    def _slot_write(self, number, data):
        for offset in range(0, LENGTH, 76):
            self._write("profile name", (0x03, 0x04, number, 0), bytes([LENGTH, 0, offset, 0]) + data[offset:offset + 76].ljust(76, b"\0"))

    def _slot_create(self, number):
        self._slot_erase(number)
        self._write("profile", (0x08, 0x05, number, 0), [0])
        self._verify("profile", (self._read((0x01, 0x8C, number, 0)) or b"\0")[0] == 1)
        self._write("profile", (0x08, 0x07, number, 0), [0])
        self._write("profile", (0x03, 0x05, number, 0))

    def _slot_erase(self, number):
        self._write("profile list", (0x03, 0x06, number, 0))

    def _slot_copy(self, source, number):
        p, stages, live = self.profile, self._read_table(source), self._live_pair()
        if stages is None:
            raise MouseAsleep("The mouse did not answer. Move it to wake it up.")
        if live in stages.pairs:
            stages = replace(stages, active=stages.pairs.index(live))
        rows, marker, _ = self._rows
        self._write("DPI stages", (0x0B, 0x04, number, 0), build_table(stages, rows, full_ids(stages.ids), marker))
        self._write_dpi(number, stages.pairs[stages.active])
        for button in p.buttons:
            block = self.get_button_block(button.slot, source)
            if block is not None:
                binding = self._decode(button.slot, block)
                flag = int(self._counts_from_zero and binding is not None and binding.kind == "clear_layer")
                self._write("button binding", (0x08, 0x04, number, button.slot), bytes([number, button.slot, flag]) + bytes(block))
        brightness = self.get_brightness(source) if p.brightness else None
        if brightness is not None:
            self._store_brightness(number, brightness)
        for led in p.led_ids if p.lighting_effects else ():
            body = self._read((0x10, 0x83, source, led), least=10)
            if body and protocol.parse_effect_body(body):
                self._write("lighting effect", (0x10, 0x03, number, led), bytes(body[:10]))

    def _select_onboard(self, number):
        self._write("onboard profile", (0x03, 0x02, 0, 0), [number])
        self._rows = self._expected = None
        self._verify("onboard profile", self.get_onboard_active() == number)

    # -- reads

    def _read_table(self, target):
        data = self._read((0x0B, 0x84, target, 0), least=7)
        parsed = parse_table(data, self.profile) if data else None
        if not parsed:
            return None
        stages, marker = parsed
        raw = bytes(data)
        if len(raw) < 36:  # a reply with fewer stages updates the last complete table
            raw = raw + self._rows[2][len(raw):] if self._rows and len(raw) == 1 + len(stages.values) * 7 else None
        rows = list(stages.pairs) + [stages.pairs[-1]] * (MAX_STAGES - len(stages.pairs))
        self._rows = rows, marker, raw or (self._rows[2] if self._rows else b"")
        return stages

    def get_stages(self, target=1):
        stages = self._read_table(target)
        if self._expected:
            wanted, until = self._expected
            if stages and stages.pairs == wanted.pairs and stages.active == wanted.active:
                self._expected = None
            elif time.monotonic() < until:
                return wanted
            else:
                self._expected = None
        return stages

    def _live_pair(self):
        """The DPI in use now, whichever profile it comes from."""
        data = self._read((0x0B, 0x81, 0, 0), least=4)
        pair = (data[0] | data[1] << 8, data[2] | data[3] << 8) if data else None
        return pair if pair and all(100 <= value <= self.profile.max_dpi for value in pair) else None

    def get_live(self):
        if self._multi:
            active = self.get_onboard_active()
            return Live(dpi=self._live_pair() if active else None, onboard_active=active)
        stages = self.get_stages()
        return Live(stages.pairs[stages.active], stages.active) if stages else Live()

    def get_battery(self):
        p = self.profile
        data = self._read((0x05, 0x81, 0, 0x01))
        percent = None
        if data:
            raw = data[0]
            if p.key == "basilisk_v3_x_hyperspeed":
                percent = int(raw / 255 * 100 + 0.5)
            elif raw > 100 or p.is_v4_family or p.key in ("naga_v2_pro", "naga_v2_hyperspeed", "naga_v3_pro", "basilisk_v3_pro_35k", "basilisk_mobile"):
                percent = int(raw / 255 * 100)
            else:
                percent = raw
            if p.key == "basilisk_mobile" and raw == 0:  # sent when it does not know
                percent = None
        if not p.rechargeable:
            return percent, False
        charging = self._read((0x05, 0x85, 0, 0x01))
        return percent, charging[0] == 1 if charging and charging[0] <= 1 else None

    def get_sleep_timeout(self):
        data = self._read((0x05, 0x84, 0, 0), least=2)
        return data[0] | data[1] << 8 if data else None

    def get_low_battery_raw(self):
        data = self._read((0x05, 0x82, 0, 0))
        return data[0] if data else None

    def get_brightness(self, target=1):
        leds = self.profile.led_ids if self._zones or self._multi else (0x01,)
        values = [self._read((0x10, 0x85, target, led)) for led in leds]
        return max((v[0] for v in values if v), default=None)

    def get_lighting(self, target=0):
        p = self.profile
        if not p.lighting_effects or not p.lighting_reads:
            return None, {}
        if not self._zones:
            data = self._read((0x10, 0x84, 0, 0), least=8)
            color = tuple(data[5:8]) if data and data[0] == 0x04 else None
            return ({"kind": "static", "primary": color}, {p.led_ids[0]: color}) if color else (None, {})
        found = {}
        for led in p.led_ids:
            data = self._read((0x10, 0x83, target, led), least=10)
            found[led] = protocol.parse_effect_body(data) if data else None
        colors = {led: effect["primary"] for led, effect in found.items() if effect and effect["kind"] == "static"}
        return found[p.led_ids[0]], colors if len(colors) == len(found) else {}

    def get_button_block(self, slot, target=1):
        """The seven bytes of an action. Most mice send the current and previous action interleaved."""
        if self.profile.key == "naga_v2_hyperspeed":
            target = 0
        data = self._read((0x08, 0x84, target, slot), least=9)
        if not data:
            return None
        if target == 0:
            return data[2:16:2] if len(data) == 16 and data[0] == slot and data[1] == 0 else None
        if len(data) >= 10 and data[0] == target and data[1] == slot:
            return data[3:10]
        if data[0] != slot:
            return None
        if len(data) < 16:
            return data[2:9]
        current, previous = data[2:16:2], data[3:16:2]
        if self._verifies_buttons or self._decode(slot, current) or not self._decode(slot, previous):
            return current
        return previous

    def _decode(self, slot, block):
        if block and block[0] == 0x0E and block[1] == 0x03 and block[2] < 5 and self._counts_from_zero:
            block = block[:2] + bytes([block[2] + 1]) + block[3:]
        return bindings.decode(slot, block, self.profile)

    @property
    def _counts_from_zero(self):
        """Repeating clicks number the buttons from 0 on Basilisk V3 and Orochi mice."""
        return not (self.profile.is_naga or self._verifies_buttons)

    def read_buttons(self, target=1):
        raw = {}
        for button in self.profile.buttons:
            block = self.get_button_block(button.slot, target)
            if block is not None:
                raw[button.slot] = bytes(block)
        return {slot: self._decode(slot, block) for slot, block in raw.items()}, raw

    def read_state(self, include_buttons=True):
        p = self.profile
        target = self.get_onboard_active()
        stages = self.get_stages(target) if target else None
        if stages is None:
            raise MouseAsleep("The mouse is connected over Bluetooth but does not answer. Move it to wake it up.")
        live = self._live_pair() if self._multi else None
        if live in stages.pairs:
            stages = replace(stages, active=stages.pairs.index(live))
        dpi = live or stages.pairs[stages.active]
        battery, charging = self.get_battery()
        lighting, zone_colors = self.get_lighting(target if self._multi else 0)
        buttons, raw = self.read_buttons(target) if include_buttons else ({}, {})
        return MouseState(
            dpi=dpi[0], dpi_y=dpi[1], stages=stages, battery=battery, charging=charging, sleep_timeout=self.get_sleep_timeout(),
            low_battery_raw=self.get_low_battery_raw() if p.low_battery else None, brightness=self.get_brightness(target) if p.brightness else None,
            lighting=lighting, zone_colors=zone_colors, onboard_active=target if self._multi else None, onboard_names=self.get_onboard_names(),
            buttons=buttons, raw_buttons=raw)

    # -- writes

    def select_stage(self, stages):
        self.set_stages(stages)

    def set_stages(self, stages):
        p = self.profile
        target = self._target()
        stages = Stages.of(stages.active, [tuple(map(p.clamp_dpi, pair)) for pair in stages.pairs], stages.ids)
        current = self._read_table(target) if self._rows is None or p.is_v4_family or self._multi else stages
        if current is None:
            raise CommandRejected("The mouse did not report its DPI settings, so nothing was changed.")
        rows, marker, raw = self._rows
        ids = full_ids(current.ids)
        if p.is_v4_family:
            table = self._v4_table(raw, stages)
        else:
            table = build_table(stages, rows, ids, marker)
        self._write("DPI stages", (0x0B, 0x04, target, 0), table)
        count = len(stages.pairs)
        self._rows = [stages.pairs[0]] * MAX_STAGES if count == 1 else list(stages.pairs) + rows[count:], marker, table
        if p.is_v4_family:
            kept = self._read((0x0B, 0x84, target, 0), attempts=3, least=7)
            self._verify("DPI stages", kept is not None and kept == table[:len(kept)] and len(kept) >= 1 + count * 7)
        elif self._multi:
            self._write_dpi(target, stages.pairs[stages.active])
            self._select_onboard(target)
        else:
            self._expected = replace(stages, ids=tuple(ids)), time.monotonic() + 1.2

    def _write_dpi(self, target, pair):
        x, y = pair
        self._write("DPI", (0x0B, 0x01, target, 0), [x & 0xFF, x >> 8, y & 0xFF, y >> 8, 0, 0])

    def _v4_table(self, raw, stages):
        """The V4 keeps extra data in its DPI table, so change only the DPI values in the table it reported."""
        ids = [raw[2 + i * 7] for i in range(MAX_STAGES)] if 36 <= len(raw) <= 38 else []
        values = [raw[2 + i * 7 + j] | raw[3 + i * 7 + j] << 8 for i in range(len(ids)) for j in (1, 3)]
        if len(set(ids)) != MAX_STAGES or not 1 <= raw[1] <= MAX_STAGES or raw[0] not in ids[:raw[1]] or not all(100 <= v <= self.profile.max_dpi for v in values):
            raise CommandRejected("The mouse did not report its complete DPI settings, so nothing was changed.")
        table = bytearray(raw.ljust(38, b"\0"))
        table[0], table[1] = ids[stages.active], len(stages.pairs)
        for i, (x, y) in enumerate(stages.pairs):
            table[3 + i * 7:7 + i * 7] = bytes([x & 0xFF, x >> 8, y & 0xFF, y >> 8])
        return bytes(table)

    def set_sleep_timeout(self, seconds):
        seconds = max(60, min(900, int(seconds)))
        self._write("sleep timeout", (0x05, 0x04, 0, 0), [seconds & 0xFF, seconds >> 8])

    def set_low_battery_raw(self, raw):
        raw = max(0x0C, min(0x3F, int(raw)))
        self._write("low battery threshold", (0x05, 0x02, 0, 0), [raw])
        self._verify("low battery threshold", self.get_low_battery_raw() == raw)

    def set_brightness(self, value):
        value = max(self.profile.min_brightness, min(255, int(value)))
        target = self._target()
        if self._multi:
            self._store_brightness(target, value)
            self._select_onboard(target)
        else:
            for led in self.profile.led_ids if self._zones else (0x00,):
                self._write("brightness", (0x10, 0x05, 0x01, led), [value])

    def _store_brightness(self, target, value):
        self._write("brightness", (0x08, 0x05, target, 0), [0])  # announces a change to the stored profile
        self._write("brightness", (0x10, 0x05, target, 0), [value])

    def set_lighting(self, zone=None, **effect):
        """`zone` limits a static colour to one LED."""
        p = self.profile
        if effect["kind"] not in p.lighting_effects or (zone is not None and zone not in p.led_ids):
            raise ValueError("this device does not have that lighting effect")
        body = bytes(protocol.lighting_effect_args(**effect)[2:]).ljust(10, b"\0")
        if not self._zones:
            self._write("lighting colour", (0x10, 0x04, 0, 0), bytes([4, 0, 0, 0, 0]) + body[4:7])
            return
        targets = (self._target(),) if self._multi else (0, 1) if p.key == "basilisk_mobile" else (0,)
        for led in p.led_ids if zone is None else (zone,):
            for target in targets:
                self._write("lighting effect", (0x10, 0x03, target, led), body)
        if self._multi:
            self._select_onboard(targets[0])

    def set_button(self, slot, binding):
        if slot not in {b.slot for b in self.profile.buttons}:
            raise ValueError(f"slot {slot} is not writable on this mouse")
        block = bindings.encode(slot, binding, self.profile)
        flag = 0
        if self._counts_from_zero:
            flag = int(binding.kind == "clear_layer")
            if block[0] == 0x0E and 1 <= block[2] <= 5:
                block = block[:2] + bytes([block[2] - 1]) + block[3:]
        target = self._target()
        self._write("button binding", (0x08, 0x04, target, slot), bytes([target, slot, flag]) + block)
        if self._verifies_buttons:
            self._verify("button binding", self.get_button_block(slot, target) == block)
        if self._multi:
            self._select_onboard(target)
