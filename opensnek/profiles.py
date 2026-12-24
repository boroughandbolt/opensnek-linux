"""Every device OpenSnek supports, and the DPI slider scale. Port of DeviceSupport.swift."""

from dataclasses import dataclass, field

RAZER_VENDOR_ID = 0x1532
BLUETOOTH_VENDOR_IDS = (0x1532, 0x068E)
MIN_DPI = 100
MAX_STAGES = 5
PREFERRED_STAGES = (800, 1600, 3200, 6400, 12000)

LOCKED = "OpenSnek can see this button, but it cannot change it yet."
UNSUPPORTED = "OpenSnek can detect this button, but this device does not expose remapping for it yet."


@dataclass(frozen=True)
class ButtonSlot:
    slot: int
    name: str
    group: str
    icon: str
    note: str = None  # why it cannot be changed; None when it can


@dataclass(frozen=True)
class Zone:
    key: str
    name: str
    led: int


@dataclass(frozen=True)
class DeviceProfile:
    key: str
    model: str
    product_ids: tuple
    max_dpi: int = 30_000
    transport: str = "usb"                 # usb or bluetooth
    buttons: tuple = ()
    read_only_buttons: tuple = ()
    lighting_effects: tuple = ()
    zones: tuple = ()
    brightness: bool = False
    min_brightness: int = 0
    brightness_leds: tuple = None          # where brightness is written, when not the zones
    brightness_read_leds: tuple = None     # where it is read, when that differs again
    lighting_reads: bool = True
    transaction_id: int = 0x1F
    button_transaction_ids: dict = field(default_factory=dict, hash=False)
    poll_rates: tuple = (125, 500, 1000)   # empty when the device has no polling rate setting
    poll_protocol: str = "standard"        # standard, extended or profile_scoped
    xy: bool = False                       # separate horizontal and vertical DPI
    scroll: bool = False                   # wheel mode, acceleration and smart reel
    onboard_profiles: int = 1
    dpi: bool = True
    power: bool = True
    low_battery: bool = True
    form: str = "mouse"                    # mouse, keyboard, keypad or accessory
    control_interfaces: tuple = (0,)       # USB interfaces that may carry settings, best first
    dpi_events: bool = False               # reports DPI button presses on USB interface 1
    frame_lights: int = 0                  # lights the app can animate one by one, 0 when it cannot
    battery_meter: bool = False            # can show a battery level with them
    validated: bool = True                 # upstream's maintainer has tried it on real hardware

    @property
    def name(self):
        return f"Razer {self.model}"

    @property
    def product_id(self):
        return self.product_ids[0]

    @property
    def bluetooth(self):
        return self.transport == "bluetooth"

    @property
    def settings_key(self):
        """Name used for this device in the settings folder."""
        return self.key + ("_bluetooth" if self.bluetooth else "")

    @property
    def led_ids(self):
        return tuple(zone.led for zone in self.zones)

    @property
    def is_v3_family(self):
        return self.key in ("basilisk_v3", "basilisk_v3_pro", "basilisk_v3_35k", "basilisk_v3_pro_35k")

    @property
    def is_v4_family(self):
        return self.key in ("basilisk_v4_hyperspeed", "basilisk_v4_hyperspeed_wired")

    @property
    def is_naga(self):
        return self.key.startswith("naga_")

    @property
    def rechargeable(self):
        return self.is_v4_family or self.key in ("basilisk_v3_pro", "basilisk_v3_pro_35k", "basilisk_mobile", "naga_pro", "naga_v2_pro", "naga_v3_pro")

    def clamp_dpi(self, value):
        return max(MIN_DPI, min(self.max_dpi, int(value)))


def _icon(slot, key):
    """Port of MouseBindingIcon.position."""
    if key.startswith("basilisk_v4"):
        found = {4: "side-trailing", 5: "side-middle", 14: "base-button", 57: "thumb-paddle", 128: "side-leading"}.get(slot)
    elif key in ("basilisk_v3", "basilisk_v3_pro", "basilisk_v3_35k", "basilisk_v3_pro_35k"):
        found = {14: "center-front", 15: "thumb-trigger", 96: "center-rear", 106: "base-button"}.get(slot)
    else:
        found = {
            "basilisk_mobile": {4: "side-middle", 5: "side-leading", 128: "side-trailing"},
            "basilisk_v3_x_hyperspeed": {57: "thumb-trigger"},
            "naga_pro": {11: "center-rear", 12: "center-front"},
            "naga_v2_pro": {96: "center-rear", 109: "center-front"},
            "naga_v2_hyperspeed": {11: "center-front", 12: "center-rear"},
            "naga_v3_pro": {11: "index-front", 12: "index-rear", 57: "pinky", 106: "center-front", 128: "center-rear"},
        }.get(key, {}).get(slot)
        if not found and key.startswith("naga_"):
            if slot == 14:
                found = "base-button"
            elif 64 <= slot <= 75:
                found = f"plate-12-key-{slot - 63}"
            elif 80 <= slot <= 85:
                found = f"plate-6-key-{slot - 79}"
    return found or {1: "left-button", 2: "right-button", 3: "wheel-press", 4: "thumb-rear", 5: "thumb-front", 9: "wheel-up", 10: "wheel-down",
                     52: "wheel-left", 53: "wheel-right", 96: "top-center"}.get(slot, "mouse")


_GROUPS = {1: "Clicks", 2: "Clicks", 3: "Wheel", 9: "Wheel", 10: "Wheel", 52: "Wheel", 53: "Wheel", 4: "Thumb", 5: "Thumb", 11: "Top", 12: "Top", 96: "Top"}
_NAMES = {1: "Left Click", 2: "Right Click", 3: "Middle Click", 4: "Back Button", 5: "Forward Button", 9: "Scroll Up", 10: "Scroll Down"}


def _slots(key, *entries):
    """Each entry is a slot number with the usual name, or (slot, name[, group[, note]])."""
    result = []
    for entry in entries:
        slot, name, group, note = ((entry,) if isinstance(entry, int) else entry) + (None,) * (4 - (1 if isinstance(entry, int) else len(entry)))
        result.append(ButtonSlot(slot, name or _NAMES[slot], group or _GROUPS.get(slot, "Mouse"), _icon(slot, key), note))
    return tuple(result)


def _panel(first, count, group):
    return [(first + i, f"Side Button {i + 1}", group) for i in range(count)]


ALL_EFFECTS = ("off", "static", "spectrum", "wave", "reactive", "pulse_random", "pulse_single", "pulse_dual")
WITHOUT_WAVE = tuple(e for e in ALL_EFFECTS if e != "wave")
WITHOUT_REACTIVE = tuple(e for e in ALL_EFFECTS if e != "reactive")
WHEEL, LOGO, UNDERGLOW = Zone("scroll_wheel", "Scroll Wheel", 0x01), Zone("logo", "Logo", 0x04), Zone("underglow", "Underglow", 0x0A)
SIDE_PANEL, BACKLIGHT = Zone("side_panel", "Side Panel", 0x05), Zone("backlight", "Backlight", 0x05)
TILTS = [(52, "Wheel Tilt Left"), (53, "Wheel Tilt Right")]


def _v3x(**settings):
    key = "basilisk_v3_x_hyperspeed"
    buttons = _slots(key, 1, 2, 3, 4, 5, (57, "Hypershift / Sniper", "Thumb"), 9, 10, (96, "DPI Cycle"))
    return DeviceProfile(key, "Basilisk V3 X HyperSpeed", max_dpi=18_000, buttons=buttons, zones=(WHEEL,), brightness=True, **settings)


def _v3_family(key, model, max_dpi, **settings):
    bluetooth = settings.get("transport") == "bluetooth"
    buttons = _slots(key, 1, 2, 3, 4, 5, 9, 10, (15, "Sensitivity Clutch", "Thumb"), *TILTS, (96, "DPI Button"))
    locked = [(106, "Profile Button", "Underside", UNSUPPORTED)] if bluetooth else [(14, "Scroll Mode Toggle", "Wheel", LOCKED), (106, "Profile Button", "Underside", LOCKED)]
    options = {"zones": (WHEEL, LOGO, UNDERGLOW), "onboard_profiles": 5, "xy": True, "brightness": True, "scroll": not bluetooth, "dpi_events": not bluetooth,
               "lighting_effects": ("static",) if bluetooth else ("off", "static", "spectrum", "wave"), **settings}
    return DeviceProfile(key, model, max_dpi=max_dpi, buttons=buttons, read_only_buttons=_slots(key, *locked), **options)


def _v4(key, **settings):
    buttons = _slots(key, 1, 2, 3, 4, 5, (52, "Scroll Left"), (53, "Scroll Right"), 9, 10, (57, "Thumb Paddle", "Thumb"),
                     (128, "Front Side Button", "Thumb"), (14, "Underside Button", "Underside"))
    return DeviceProfile(key, "Basilisk V4 HyperSpeed", max_dpi=33_000, buttons=buttons, brightness=True, control_interfaces=(3, 0), **settings)


def _mobile(**settings):
    key = "basilisk_mobile"
    buttons = _slots(key, 1, 2, 3, 4, 5, (128, "AI Prompt Master", "Thumb"), (52, "Scroll Left"), (53, "Scroll Right"), 9, 10)
    return DeviceProfile(key, "Basilisk Mobile", max_dpi=18_000, buttons=buttons, lighting_effects=WITHOUT_WAVE, zones=(LOGO,), brightness=True,
                         min_brightness=1, xy=True, validated=False, **settings)


def _naga_pro(**settings):
    key = "naga_pro"
    buttons = _slots(key, 1, 2, 3, 9, 10, (11, "DPI Down"), (12, "DPI Up"), *TILTS, (14, "Profile Button", "Underside"),
                     (5, "Panel Button 1", "2-Button Panel"), (4, "Panel Button 2", "2-Button Panel"), *_panel(80, 6, "6-Button Panel"), *_panel(64, 12, "12-Button Panel"))
    return DeviceProfile(key, "Naga Pro", max_dpi=20_000, buttons=buttons, zones=(WHEEL, LOGO), brightness=True, onboard_profiles=5, validated=False, **settings)


def _naga_v2_pro(**settings):
    key = "naga_v2_pro"
    buttons = _slots(key, 1, 2, 3, 9, 10, *TILTS, (14, "Bottom Button", "Underside"), (5, "Panel Button 1", "2-Button Panel"), (4, "Panel Button 2", "2-Button Panel"),
                     *_panel(64, 12, "12-Button Panel"), *_panel(80, 6, "6-Button Panel"))
    locked = _slots(key, (96, "DPI Stage Down", None, LOCKED), (109, "DPI Stage Up", None, LOCKED))
    return DeviceProfile(key, "Naga V2 Pro", max_dpi=30_000, buttons=buttons, read_only_buttons=locked, zones=(LOGO, SIDE_PANEL), brightness=True, validated=False, **settings)


def _naga_v2_hyperspeed(**settings):
    key = "naga_v2_hyperspeed"
    buttons = _slots(key, 1, 2, 3, 9, 10, *TILTS, (11, "DPI Up"), (12, "DPI Down"), *_panel(64, 12, "Side Panel"))
    return DeviceProfile(key, "Naga V2 HyperSpeed", max_dpi=30_000, buttons=buttons, lighting_reads=False, validated=False, **settings)


def _naga_v3_pro(**settings):
    key = "naga_v3_pro"
    buttons = _slots(key, 1, 2, 3, 9, 10, (11, "Index Button (front)"), (12, "Index Button (rear)"), *TILTS, (57, "Pinky Button", "Pinky"),
                     (106, "Scroll Button (front)", "Wheel"), (128, "Scroll Button (rear)", "Wheel"), (14, "Profile Button", "Underside"),
                     (5, "Panel Button (front)", "2-Button Panel"), (4, "Panel Button (rear)", "2-Button Panel"), *_panel(80, 6, "6-Button Panel"), *_panel(64, 12, "12-Button Panel"))
    return DeviceProfile(key, "Naga V3 Pro", max_dpi=50_000, buttons=buttons, lighting_effects=ALL_EFFECTS, zones=(WHEEL, LOGO, SIDE_PANEL), brightness=True,
                         xy=True, validated=False, **settings)


def _lights_only(key, model, product_id, form, **settings):
    return DeviceProfile(key, model, (product_id,), form=form, brightness=True, dpi=False, power=False, low_battery=False, poll_rates=(), validated=False, **settings)


BLUETOOTH = {"transport": "bluetooth", "poll_rates": (), "low_battery": False}
BASILISK_V3_X = _v3x(product_ids=(0x00B9,), lighting_effects=ALL_EFFECTS, dpi_events=True)

ALL_PROFILES = (
    # USB cable or 2.4 GHz receiver
    BASILISK_V3_X,
    _v3_family("basilisk_v3", "Basilisk V3", 26_000, product_ids=(0x0099,), control_interfaces=(3,), frame_lights=14, validated=False),
    _v3_family("basilisk_v3_pro", "Basilisk V3 Pro", 30_000, product_ids=(0x00AA, 0x00AB), frame_lights=14, battery_meter=True),
    _v3_family("basilisk_v3_35k", "Basilisk V3 35K", 35_000, product_ids=(0x00CB,), control_interfaces=(3,), frame_lights=14),
    _v3_family("basilisk_v3_pro_35k", "Basilisk V3 Pro 35K Phantom Green Edition", 35_000, product_ids=(0x00D6, 0x00D7), zones=(WHEEL, UNDERGLOW), onboard_profiles=1, validated=False),
    _v4("basilisk_v4_hyperspeed", product_ids=(0x00EA,), lighting_effects=WITHOUT_REACTIVE, zones=(Zone("underglow", "Underglow", 0x00),), xy=True,
        brightness_read_leds=(0x0A,), poll_protocol="profile_scoped"),
    _v4("basilisk_v4_hyperspeed_wired", product_ids=(0x00EB,), lighting_effects=WITHOUT_REACTIVE, zones=(UNDERGLOW,), poll_protocol="extended", poll_rates=(125, 250, 500, 1000), validated=False),
    _mobile(product_ids=(0x00D3, 0x00D4)),
    _naga_pro(product_ids=(0x008F, 0x0090)),
    _naga_v2_pro(product_ids=(0x00A7, 0x00A8), lighting_effects=ALL_EFFECTS, onboard_profiles=5, brightness_leds=(0x00,), brightness_read_leds=(0x04,), frame_lights=1),
    _naga_v2_hyperspeed(product_ids=(0x00B4,), button_transaction_ids={
        64: 0x07, 65: 0x1C, 66: 0x1D, 67: 0x1E, 68: 0x00, 69: 0x01, 70: 0x02, 71: 0x03, 72: 0x08, 73: 0x04, 74: 0x05, 75: 0x06}),
    _naga_v3_pro(product_ids=(0x00E7, 0x00E8), control_interfaces=(3, 0)),
    DeviceProfile("basilisk", "Basilisk", (0x0064,), 16_000, lighting_effects=WITHOUT_WAVE, zones=(WHEEL, LOGO), brightness=True, xy=True, power=False, low_battery=False, validated=False),
    DeviceProfile("lancehead_tournament_edition", "Lancehead Tournament Edition", (0x0060,), 16_000, lighting_effects=ALL_EFFECTS, brightness=True, xy=True, power=False, low_battery=False,
                  zones=(WHEEL, LOGO, Zone("left_side", "Left Side", 0x11), Zone("right_side", "Right Side", 0x10)), validated=False),
    _lights_only("huntsman_mini", "Huntsman Mini", 0x0257, "keyboard", lighting_effects=ALL_EFFECTS, zones=(BACKLIGHT,), control_interfaces=(2,)),
    _lights_only("tartarus_pro", "Tartarus Pro", 0x0244, "keypad", lighting_effects=ALL_EFFECTS, zones=(BACKLIGHT,), brightness_leds=(0x00,), control_interfaces=(2,)),
    _lights_only("mouse_dock", "Mouse Dock", 0x007E, "accessory", lighting_effects=("off", "static", "spectrum", "pulse_random", "pulse_single", "pulse_dual"),
                 zones=(Zone("logo", "Logo", 0x00),), lighting_reads=False, frame_lights=1, battery_meter=True),
    _lights_only("mouse_dock_pro", "Mouse Dock Pro", 0x00A4, "accessory", lighting_effects=("off", "static", "wave", "spectrum", "pulse_random", "pulse_single", "pulse_dual"),
                 zones=(Zone("logo", "Logo", 0x00),), brightness_read_leds=(0x0F,), transaction_id=0xFF),
    # Bluetooth
    _v3x(product_ids=(0x00BA,), lighting_effects=("static",), **BLUETOOTH),
    _v3_family("basilisk_v3_pro", "Basilisk V3 Pro", 30_000, product_ids=(0x00AC,), **BLUETOOTH),
    _v3_family("basilisk_v3_pro_35k", "Basilisk V3 Pro 35K Phantom Green Edition", 35_000, product_ids=(0x00D8,), zones=(WHEEL, UNDERGLOW), onboard_profiles=1, validated=False, **BLUETOOTH),
    _v4("basilisk_v4_hyperspeed", product_ids=(0x00EC,), zones=(UNDERGLOW,), xy=True, lighting_reads=False, **{**BLUETOOTH, "low_battery": True}),
    _mobile(product_ids=(0x00D5,), **BLUETOOTH),
    DeviceProfile("orochi_v2", "Orochi V2", (0x0095,), 18_000, buttons=_slots("orochi_v2", 1, 2, 3, 4, 5, 9, 10, (96, "DPI Cycle")), **BLUETOOTH),
    _naga_pro(product_ids=(0x0092,), **BLUETOOTH),
    _naga_v2_pro(product_ids=(0x00A9,), lighting_effects=("static",), **BLUETOOTH),
    _naga_v2_hyperspeed(product_ids=(0x00B5,), **BLUETOOTH),
    _naga_v3_pro(product_ids=(0x00E9,), **BLUETOOTH),
)

USB_PROFILES = {product: p for p in ALL_PROFILES if not p.bluetooth for product in p.product_ids}
BLUETOOTH_PROFILES = {product: p for p in ALL_PROFILES if p.bluetooth for product in p.product_ids}


def slider_segments(maximum):
    """[(pos_lo, pos_hi, dpi_lo, dpi_hi, step)] matching DeviceProfiles.sliderSegments."""
    anchors = [(0.5, 2_000, 100), (0.75, 10_000, 250), (0.9, 20_000, 500)]
    segments, pos, dpi = [], 0.0, MIN_DPI
    for anchor_pos, anchor_dpi, step in anchors:
        if maximum <= anchor_dpi:
            segments.append((pos, 1.0, dpi, maximum, step))
            return segments
        segments.append((pos, anchor_pos, dpi, anchor_dpi, step))
        pos, dpi = anchor_pos, anchor_dpi
    segments.append((pos, 1.0, dpi, maximum, 1_000))
    return segments


def dpi_to_position(value, maximum):
    value = max(MIN_DPI, min(maximum, value))
    for p0, p1, d0, d1, _ in slider_segments(maximum):
        if value <= d1:
            return p0 + (p1 - p0) * (value - d0) / (d1 - d0)
    return 1.0


def position_to_dpi(position, maximum):
    position = max(0.0, min(1.0, position))
    for p0, p1, d0, d1, step in slider_segments(maximum):
        if position <= p1:
            raw = d0 + (position - p0) / (p1 - p0) * (d1 - d0)
            return max(d0, min(d1, int(raw / step + 0.5) * step))
    return maximum


def slider_markers(maximum):
    return [MIN_DPI] + [segment[3] for segment in slider_segments(maximum)]


def marker_label(value):
    if value >= 1000 and value % 1000 == 0:
        return f"{value // 1000}K"
    if value >= 1000 and value % 500 == 0:
        return f"{value / 1000:.1f}K"
    return str(value)


def threshold_percent(raw):
    raw = max(0x0C, min(0x3F, raw))
    return int(5.0 + (raw - 0x0C) / (0x3F - 0x0C) * 20.0 + 0.5)
