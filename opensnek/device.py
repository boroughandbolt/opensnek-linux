"""Mouse commands and state over USB. Port of the USB parts of BridgeClient."""

import time
from dataclasses import dataclass, field, replace

from . import bindings, protocol
from .onboard import LENGTH, OWNER, OnboardProfiles
from .profiles import MAX_STAGES
from .transport import CommandRejected, MouseAsleep


@dataclass(frozen=True)
class Stages:
    active: int
    values: tuple     # horizontal DPI of each stage
    ids: tuple        # the mouse's own number for each stage
    ys: tuple = None  # vertical DPI, the same as horizontal unless set apart

    def __post_init__(self):
        if self.ys is None:
            object.__setattr__(self, "ys", self.values)

    @property
    def pairs(self):
        return tuple(zip(self.values, self.ys))

    @classmethod
    def of(cls, active, pairs, ids):
        return cls(active, tuple(x for x, _ in pairs), tuple(ids), tuple(y for _, y in pairs))


@dataclass(frozen=True)
class MouseState:
    dpi: int = None
    stages: Stages = None
    dpi_y: int = None
    serial: str = None
    firmware: str = None
    battery: int = None
    charging: bool = None
    poll_rate: int = None
    sleep_timeout: int = None
    low_battery_raw: int = None
    brightness: int = None
    lighting: dict = None
    zone_colors: dict = field(default_factory=dict)  # LED -> colour, when every zone shows a static colour
    scroll_mode: int = None                          # 0 tactile, 1 free spin
    scroll_acceleration: bool = None
    scroll_smart_reel: bool = None
    onboard_active: int = None
    onboard_names: dict = field(default_factory=dict)  # number -> name of each profile stored on the mouse
    buttons: dict = field(default_factory=dict)      # slot -> Binding, or None for an unknown action
    raw_buttons: dict = field(default_factory=dict)  # slot -> 7 raw bytes


@dataclass(frozen=True)
class Live:
    """What can change on the mouse itself while the app is open."""
    dpi: tuple = None
    active: int = None
    onboard_active: int = None


class Mouse(OnboardProfiles):
    """Settings of one device on a USB cable or receiver.

    Mice with several onboard profiles store settings per profile. Every write goes to the profile
    in use at that moment, read from the mouse first, so the others are never touched. Only the methods
    in onboard.py work on another profile."""

    def __init__(self, profile, transport):
        self.profile = profile
        self.transport = transport
        self._v4_table = None  # last complete DPI table of a Basilisk V4, needed to change it safely

    # -- plumbing

    def _perform(self, class_id, cmd_id, size, args=(), attempts=6, delay=0.030, transaction_id=None):
        txn = self.profile.transaction_id if transaction_id is None else transaction_id
        return self.transport.exchange(protocol.create_report(txn, class_id, cmd_id, size, args), attempts, delay)

    def _read(self, *command, **options):
        response = self._perform(*command, **options)
        return response if response is not None and response[0] == protocol.STATUS_OK else None

    def _write(self, what, *command, **options):
        response = self._perform(*command, **options)
        if response is None:
            raise MouseAsleep("The mouse did not answer. Move it to wake it up.")
        if response[0] != protocol.STATUS_OK:
            raise CommandRejected(f"The mouse rejected the new {what}.")
        return response

    @staticmethod
    def _verify(what, matches):
        if not matches:
            raise CommandRejected(f"The mouse did not keep the new {what}.")

    # -- onboard profiles

    @property
    def _multi(self):
        return self.profile.onboard_profiles > 1

    def get_onboard_active(self):
        if not self._multi:
            return 1
        r = self._read(0x05, 0x84, 0x00)
        return r[8] if r and 1 <= r[8] <= self.profile.onboard_profiles else None

    def _target(self):
        active = self.get_onboard_active()
        if active is None:
            raise CommandRejected("The mouse did not say which onboard profile is in use, so nothing was changed.")
        return active

    def _slot_list(self):
        r = self._read(0x05, 0x81, 0x00)
        if not r or not 1 <= r[5] <= 80:
            return None
        return sorted({n for n in r[9:8 + r[5]] if 1 <= n <= self.profile.onboard_profiles})

    def _slot_read(self, number, length):
        """At least this much of a profile's description, or None when a part is missing."""
        text = b""
        for offset in range(0, length, 75):
            r = self._read(0x05, 0x88, 0x50, [number, offset >> 8, offset & 0xFF, 0x00, LENGTH])
            if not r or r[8] != number or (r[9] << 8 | r[10]) != offset:
                return None
            text += r[13:88]
        return text[:LENGTH]

    def _slot_write(self, number, data):
        for offset in range(0, LENGTH, 75):
            args = bytes([number, offset >> 8, offset & 0xFF, 0x00, LENGTH]) + data[offset:offset + 75].ljust(75, b"\0")
            try:
                self._write("profile name", 0x05, 0x08, 0x50, args, attempts=16, delay=0.050)
            except (MouseAsleep, CommandRejected):
                if offset < OWNER.stop:
                    raise  # mice may refuse the unused end; what matters is read back afterwards
            time.sleep(0.025)

    def _slot_create(self, number):
        r = self._write("profile", 0x05, 0x02, 0x01, [number])
        self._verify("profile", r[8] == number)

    def _slot_erase(self, number):
        self._write("profile list", 0x05, 0x03, 0x01, [number])

    def _slot_copy(self, source, number):
        p = self.profile
        stages, dpi = self.get_stages(), self.get_dpi()
        if stages is None or dpi is None:
            raise MouseAsleep("The mouse did not answer. Move it to wake it up.")
        self._store_stages(number, replace(stages, active=resolve_active(stages, dpi)))
        for button in p.buttons:
            block = self.get_button_block(button.slot, source)
            if block is not None:
                self._write_button(number, button.slot, block)
        for led in p.led_ids:
            r = self._read(0x0F, 0x84, 0x03, [source, led])
            if r:
                self._write("brightness", 0x0F, 0x04, 0x03, [number, led, r[10]])
            r = self._get_effect(led, source) if p.lighting_effects else None
            effect = protocol.parse_lighting_effect(r) if r else None
            if effect:
                self._write_effect(number, led, effect)
        for command in (0x14, 0x16, 0x17) if p.scroll else ():
            value = self._get_scroll(command | 0x80, source)
            if value is not None:
                self._write("wheel setting", 0x02, command, 0x02, [number, value])

    def _select_onboard(self, number):
        """Also makes the mouse load what was just stored in the profile."""
        r = self._write("onboard profile", 0x05, 0x04, 0x01, [number])
        self._verify("onboard profile", r[8] == number and self.get_onboard_active() == number)

    # -- reads

    def get_dpi(self):
        r = self._read(0x04, 0x85, 0x07, [0x00])
        return (r[9] << 8 | r[10], r[11] << 8 | r[12]) if r else None

    def get_stages(self):
        r = self._read(0x04, 0x86, 0x26)
        if r and self.profile.is_v4_family:
            self._v4_table = v4_table(r[8:46], self._v4_table, self.profile) or self._v4_table
        return parse_stages(r, self.profile) if r else None

    def get_poll_rate(self):
        command, size, args, index = {"standard": (0x85, 1, (), 8), "extended": (0xC0, 2, (0, 0), 9), "profile_scoped": (0x8E, 2, (1,), 9)}[self.profile.poll_protocol]
        r = self._read(0x00, command, size, args)
        if not r or (index == 9 and r[8] != args[0]):
            return None
        rates = protocol.RAW_TO_POLL_RATE if self.profile.poll_protocol != "extended" else protocol.RAW_TO_EXTENDED_POLL_RATE
        return rates.get(r[index])

    def get_battery(self):
        r = self._read(0x07, 0x80, 0x02) if self.profile.power else None
        if not r:
            return None, None
        charging = self._read(0x07, 0x84, 0x02)
        return protocol.parse_battery_percent(r), protocol.parse_charging(charging) if charging else None

    def get_serial(self):
        r = self._read(0x00, 0x82, 0x16)
        if not r:
            return None
        return r[8:30].split(b"\0")[0].decode("ascii", "replace").strip() or None

    def get_firmware(self):
        r = self._read(0x00, 0x81, 0x02)
        return f"{r[8]}.{r[9]}" if r else None

    def get_sleep_timeout(self):
        r = self._read(0x07, 0x83, 0x02)
        return (r[8] << 8 | r[9]) if r else None

    def get_low_battery_raw(self):
        r = self._read(0x07, 0x81, 0x01)
        return r[8] if r else None

    def get_brightness(self, layer=1):
        p = self.profile
        leds = p.brightness_read_leds or p.brightness_leds or p.led_ids
        replies = [self._read(0x0F, 0x84, 0x03, [layer, led]) for led in leds]
        return max((r[10] for r in replies if r), default=None)

    def _get_effect(self, led, layer):
        return self._read(0x0F, 0x82, 0x0C, [layer, led] + [0] * 10)

    def get_lighting(self, layer=1):
        """The effect shown, and each zone's colour when all of them are static."""
        p = self.profile
        if not p.lighting_effects or not p.lighting_reads:
            return None, {}
        leds = (0x0A,) if p.is_v4_family else p.led_ids
        effects = [protocol.parse_lighting_effect(r) if r else None for r in (self._get_effect(led, layer) for led in leds)]
        colors = {led: e["primary"] for led, e in zip(p.led_ids, effects) if e and e["kind"] == "static"}
        return effects[0], colors if len(colors) == len(p.led_ids) else {}

    def _get_scroll(self, command, layer):
        r = self._read(0x02, command, 0x02, [layer, 0x00])
        return r[9] if r else None

    def get_button_block(self, slot, layer=1):
        r = self._read(0x02, 0x8C, 0x0A, [layer, slot, 0] + [0] * 7, attempts=12, delay=0.040)
        return bindings.extract_block(r, layer, slot, self.profile) if r else None

    def read_buttons(self, layer=1):
        raw = {}
        for button in self.profile.buttons:
            block = self.get_button_block(button.slot, layer)
            if block is not None:
                raw[button.slot] = block
        return {slot: bindings.decode(slot, block, self.profile) for slot, block in raw.items()}, raw

    def get_live(self):
        dpi = self.get_dpi() if self.profile.dpi else None
        return Live(dpi=dpi, onboard_active=self.get_onboard_active() if self._multi and dpi else None)

    def read_state(self, include_buttons=True):
        p, dpi, stages = self.profile, None, None
        asleep = MouseAsleep("The receiver is connected, but the mouse is asleep. Move it to wake it up.")
        if p.dpi:
            dpi = self.get_dpi()  # doubles as the reachability check, as in OpenSnek
            if dpi is None:
                raise asleep
        serial, firmware = self.get_serial(), self.get_firmware()
        if not p.dpi and serial is None and firmware is None:
            raise asleep
        layer = self._target()
        if p.dpi:
            stages = self.get_stages() or Stages.of(0, (dpi,), (1,))
            stages = replace(stages, active=resolve_active(stages, dpi))
        battery, charging = self.get_battery()
        lighting, zone_colors = self.get_lighting(layer)
        buttons, raw = self.read_buttons(layer) if include_buttons else ({}, {})
        accelerated, smart = (self._get_scroll(c, layer) if p.scroll else None for c in (0x96, 0x97))
        return MouseState(
            dpi=dpi and dpi[0], dpi_y=dpi and dpi[1], stages=stages, serial=serial, firmware=firmware, battery=battery, charging=charging,
            poll_rate=self.get_poll_rate() if p.poll_rates else None, sleep_timeout=self.get_sleep_timeout() if p.power else None,
            low_battery_raw=self.get_low_battery_raw() if p.low_battery else None, brightness=self.get_brightness(layer) if p.brightness else None,
            lighting=lighting, zone_colors=zone_colors, scroll_mode=self._get_scroll(0x94, layer) if p.scroll else None,
            scroll_acceleration=None if accelerated is None else accelerated != 0, scroll_smart_reel=None if smart is None else smart != 0,
            onboard_active=layer if self._multi else None, onboard_names=self.get_onboard_names(), buttons=buttons, raw_buttons=raw)

    # -- writes

    def _write_dpi(self, x, y, layer=0):
        x, y = self.profile.clamp_dpi(x), self.profile.clamp_dpi(y)
        self._write("DPI", 0x04, 0x05, 0x07, [layer, x >> 8, x & 0xFF, y >> 8, y & 0xFF])

    def _set_live_dpi(self, pair):
        """This DPI now, without storing it."""
        self._write_dpi(*pair)
        if not self._projects_writes:
            self._verify("DPI", self.get_dpi() == tuple(pair))

    @property
    def _projects_writes(self):
        """The V3 X can report the old values right after accepting new ones, so OpenSnek does not read them back."""
        return self.profile.key == "basilisk_v3_x_hyperspeed"

    def select_stage(self, stages):
        """Switch to `stages.active`."""
        if self.profile.is_v4_family or self._multi:
            self.set_stages(stages)
        else:
            self._set_live_dpi(stages.pairs[stages.active])

    def set_stages(self, stages):
        """Write the stage table, then make the active stage live."""
        stages = Stages.of(stages.active, [tuple(map(self.profile.clamp_dpi, pair)) for pair in stages.pairs], stages.ids)
        if self.profile.is_v4_family:
            return self._set_v4_stages(stages)
        if self._multi:
            return self._set_onboard_stages(stages)
        live = stages.pairs[stages.active]
        try:
            self._write("DPI stages", 0x04, 0x06, 0x26, stage_write_args(stages, self.profile))
        except CommandRejected:
            if len(stages.values) > 1:  # one stage works as a plain DPI value, as in OpenSnek
                raise
        else:
            if len(stages.values) > 1 and not self._projects_writes:
                self._verify_stages(stages)
        self._set_live_dpi(live)

    def _verify_stages(self, stages):
        kept = self.get_stages()
        self._verify("DPI stages", kept is not None and kept.pairs[:len(stages.values)] == stages.pairs and kept.active == stages.active)

    def _store_stages(self, layer, stages):
        """Put the stages in a stored profile. Returns the table written."""
        r = self._read(0x04, 0x86, 0x26, [layer])
        stored = parse_stages(r, self.profile) if r else None
        table = stages
        if stored and len(stored.values) == MAX_STAGES and len(stages.values) < MAX_STAGES:
            # The slot always holds five rows; keep its own numbering and fill the spare rows.
            table = Stages.of(stored.active, stages.pairs + (stages.pairs[-1],) * (MAX_STAGES - len(stages.values)), stored.ids)
        elif stored:
            table = replace(stages, ids=stored.ids)
        self._write("DPI stages", 0x04, 0x06, 0x26, stage_write_args(table, self.profile, layer, declared=MAX_STAGES))
        self._write_dpi(*stages.pairs[stages.active], layer=layer)
        return table

    def _set_onboard_stages(self, stages):
        layer, live = self._target(), stages.pairs[stages.active]
        table = self._store_stages(layer, stages)
        self._select_onboard(layer)
        if len(stages.values) < MAX_STAGES:
            self._write("DPI stages", 0x04, 0x06, 0x26, stage_write_args(replace(stages, ids=table.ids), self.profile, 0))
            self._write_dpi(*live)

    def _set_v4_stages(self, stages):
        """The V4 keeps extra data in its DPI table, so change only the DPI values in the table it reported."""
        r = self._read(0x04, 0x86, 0x26, [0x01])
        table = v4_table(r[8:46], self._v4_table, self.profile) if r else None
        if table is None:
            raise CommandRejected("The mouse did not report its complete DPI settings, so nothing was changed.")
        args = bytearray(table)
        args[0], args[1], args[2] = 1, table[3 + stages.active * 7], len(stages.values)
        for i, (x, y) in enumerate(stages.pairs):
            args[4 + i * 7:8 + i * 7] = bytes([x >> 8, x & 0xFF, y >> 8, y & 0xFF])
        self._write("DPI stages", 0x04, 0x06, 0x26, args)
        self._v4_table = bytes(args)
        r, used = self._read(0x04, 0x86, 0x26, [0x01]), 3 + len(stages.values) * 7
        self._verify("DPI stages", r is not None and r[8:8 + used] == bytes(args[:used]))

    def set_poll_rate(self, hz):
        if hz not in self.profile.poll_rates:
            raise ValueError(f"{hz} Hz is not a polling rate of this mouse")
        kind = self.profile.poll_protocol
        command, size, args = {
            "standard": (0x05, 1, [protocol.POLL_RATE_TO_RAW.get(hz)]), "extended": (0x40, 2, [0, protocol.EXTENDED_POLL_RATE_TO_RAW.get(hz)]),
            "profile_scoped": (0x0E, 2, [1, protocol.POLL_RATE_TO_RAW.get(hz)])}[kind]
        self._write("polling rate", 0x00, command, size, args)
        if kind != "standard":
            self._verify("polling rate", self.get_poll_rate() == hz)

    def set_sleep_timeout(self, seconds):
        seconds = max(60, min(900, int(seconds)))
        self._write("sleep timeout", 0x07, 0x03, 0x02, [seconds >> 8, seconds & 0xFF])
        if self.profile.is_v4_family:
            self._verify("sleep timeout", self.get_sleep_timeout() == seconds)

    def set_low_battery_raw(self, raw):
        raw = max(0x0C, min(0x3F, int(raw)))
        self._write("low battery threshold", 0x07, 0x01, 0x01, [raw])
        if self.profile.is_v4_family:
            self._verify("low battery threshold", self.get_low_battery_raw() == raw)

    def set_brightness(self, value):
        p, value = self.profile, max(self.profile.min_brightness, min(255, int(value)))
        layer = self._target()
        # Stored profiles keep one brightness per zone, even where the live one is shared.
        for led in p.led_ids if self._multi else p.brightness_leds or p.led_ids:
            self._write("brightness", 0x0F, 0x04, 0x03, [layer, led, value])
        if self._multi:
            self._select_onboard(layer)
        if p.is_v4_family:
            self._verify("brightness", self.get_brightness() == value)

    def set_lighting(self, zone=None, **effect):
        """`zone` limits a static colour to one LED."""
        p = self.profile
        if effect["kind"] not in p.lighting_effects or (zone is not None and zone not in p.led_ids):
            raise ValueError("this device does not have that lighting effect")
        layer = self._target()
        for led in p.led_ids if zone is None else (zone,):
            if p.key == "basilisk_v4_hyperspeed" and effect["kind"] == "wave":
                led = 0x0A
            args = self._write_effect(layer, led, effect)
            if p.is_v4_family:
                r = self._get_effect(led, 1)
                self._verify("lighting effect", r is not None and r[9] == 0x0A and list(r[10:8 + len(args)]) == args[2:])
        if self._multi:
            self._select_onboard(layer)

    def _write_effect(self, layer, led, effect):
        args = protocol.lighting_effect_args(led=led, **effect)
        args[0] = layer
        self._write("lighting effect", 0x0F, 0x02, len(args), args)
        return args

    # -- animated lighting, drawn by the app one frame at a time

    def is_awake(self):
        """A receiver accepts frames for a sleeping mouse, so ask the mouse itself."""
        return (self.get_dpi() if self.profile.dpi else self.get_firmware()) is not None

    def show_frame(self, colors):
        """Show one colour per light. The mouse forgets it when it restarts; nothing is stored."""
        args = [0x01, 0, 0, len(colors) - 1, 0] + [value for color in colors for value in color]
        self._write("lighting frame", 0x0F, 0x03, len(args), args, attempts=20, delay=0.002)

    def remember_lighting(self):
        """What restore_lighting() needs to bring back the stored lighting."""
        p = self.profile
        if self._multi or not p.lighting_reads:
            return {}
        replies = {led: self._get_effect(led, 1) for led in p.led_ids}
        effects = {led: protocol.parse_lighting_effect(r) for led, r in replies.items() if r}
        return {led: effect for led, effect in effects.items() if effect}

    def restore_lighting(self, remembered):
        if self._multi:
            self._select_onboard(self._target())
        for led, effect in remembered.items():
            self._write_effect(1, led, effect)

    def _set_scroll(self, what, command, value):
        layer = self._target()
        self._write(what, 0x02, command, 0x02, [layer, value])
        if self._multi:
            self._select_onboard(layer)

    def set_scroll_mode(self, mode):
        self._set_scroll("wheel mode", 0x14, 1 if mode == 1 else 0)

    def set_scroll_acceleration(self, on):
        self._set_scroll("scroll acceleration", 0x16, int(bool(on)))

    def set_scroll_smart_reel(self, on):
        self._set_scroll("smart reel setting", 0x17, int(bool(on)))

    def set_button(self, slot, binding):
        if slot not in {b.slot for b in self.profile.buttons}:
            raise ValueError(f"slot {slot} is not writable on this mouse")
        block = bindings.encode(slot, binding, self.profile)
        stored = self._target()
        for layer in (stored, 0):  # stored on the mouse, then the live layer
            self._write_button(layer, slot, block)
            if self.profile.is_v4_family:
                self._verify("button binding", self.get_button_block(slot, layer) == block)

    def _write_button(self, layer, slot, block):
        self._write("button binding", 0x02, 0x0C, 0x0A, [layer, slot, 0] + list(block), attempts=12, delay=0.040,
                    transaction_id=self.profile.button_transaction_ids.get(slot))


def resolve_active(stages, live):
    """The stage token can be stale; trust the live DPI when it matches exactly one stage."""
    matches = [i for i, pair in enumerate(stages.pairs) if pair == tuple(live)]
    return matches[0] if len(matches) == 1 else stages.active


def active_index(token, ids, count):
    if token in ids:
        return list(ids).index(token)
    return token - 1 if 1 <= token <= count else max(0, min(count - 1, token))


def parse_stages(r, profile):
    if len(r) < 12 or r[0] != protocol.STATUS_OK:
        return None
    count = max(1, min(MAX_STAGES, r[10]))
    ids, pairs = [], []
    for i in range(count):
        row = r[11 + i * 7:18 + i * 7]
        if len(row) < 7:
            break
        ids.append(row[0])
        x, y = profile.clamp_dpi(row[1] << 8 | row[2]), profile.clamp_dpi(row[3] << 8 | row[4])
        pairs.append((x, y if profile.xy else x))
    return Stages.of(active_index(r[9], ids, len(pairs)), pairs, ids) if pairs else None


def full_ids(ids, first=0):
    """Five stage numbers, continuing from the ones the mouse reported."""
    ids = list(ids[:MAX_STAGES]) or [first]
    while len(ids) < MAX_STAGES:
        ids.append((ids[-1] + 1) & 0xFF)
    return ids


def stage_write_args(stages, profile, layer=1, declared=None):
    """Always five rows; unused rows repeat the last stage. Port of usbDPIStageWriteArgs."""
    count = max(1, min(MAX_STAGES, len(stages.values)))
    ids = full_ids(stages.ids)
    pairs = [(profile.clamp_dpi(x), profile.clamp_dpi(y)) for x, y in stages.pairs[:MAX_STAGES]]
    pairs += [pairs[-1]] * (MAX_STAGES - len(pairs))
    args = [layer, ids[max(0, min(count - 1, stages.active))], declared or count]
    for stage_id, (x, y) in zip(ids, pairs):
        args += [stage_id, x >> 8, x & 0xFF, y >> 8, y & 0xFF, 0, 0]
    return args


def v4_table(payload, previous, profile):
    """A complete 38-byte DPI table, or None. A reply with fewer stages updates the last complete one."""
    payload = bytes(payload)
    if len(payload) != 38 or not 1 <= payload[2] <= MAX_STAGES:
        return None
    count, table = payload[2], payload
    if count < MAX_STAGES:
        if previous is None:
            return None
        used = 3 + count * 7
        table = payload[:used] + previous[used:]
    rows = [table[3 + i * 7:10 + i * 7] for i in range(MAX_STAGES)]
    ids = [row[0] for row in rows]
    in_range = all(100 <= (row[i] << 8 | row[i + 1]) <= profile.max_dpi for row in rows for i in (1, 3))
    return table if len(set(ids)) == MAX_STAGES and table[1] in ids[:count] and in_range else None
