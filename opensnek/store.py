"""Settings kept on this computer: connect behaviour, saved profiles and the original button backup."""

import json
import os
import tempfile
from pathlib import Path

from .bindings import DEFAULT_CLUTCH_DPI, KINDS, Binding, available_kinds


def default_directory():
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "opensnek"


class Store:
    def __init__(self, directory=None):
        self.directory = Path(directory) if directory else default_directory()
        self.path = self.directory / "settings.json"
        try:
            self.data = json.loads(self.path.read_text())
            if not isinstance(self.data, dict):
                raise ValueError("not an object")
        except FileNotFoundError:
            self.data = {}
        except (OSError, ValueError):
            # Keep an unreadable file for inspection rather than overwriting it.
            try:
                self.path.replace(self.path.with_suffix(".broken.json"))
            except OSError:
                pass
            self.data = {}

    def _write(self, path, data):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, temporary = tempfile.mkstemp(dir=self.directory, prefix=path.name)
        with os.fdopen(fd, "w") as handle:
            json.dump(data, handle, indent=2)
        os.replace(temporary, path)

    def device(self, key):
        return self.data.setdefault("devices", {}).setdefault(key, {})

    def save(self):
        self._write(self.path, self.data)

    def backup_buttons_once(self, key, raw_buttons):
        """Record how the buttons were set before OpenSnek changed anything. Never overwritten."""
        path = self.directory / f"original-buttons-{key}.json"
        if raw_buttons and not path.exists():
            self._write(path, {str(slot): block.hex() for slot, block in raw_buttons.items()})
        return path


SETTINGS = {"poll_rate": None, "sleep_timeout": (60, 900), "low_battery_raw": (0x0C, 0x3F), "brightness": (0, 255),
            "scroll_mode": (0, 1), "scroll_acceleration": (0, 1), "scroll_smart_reel": (0, 1)}


def snapshot(state):
    """The user-editable settings of a mouse as JSON-ready data."""
    result = {}
    if state.stages:
        result.update(stages=list(state.stages.values), stages_y=list(state.stages.ys), active=state.stages.active)
    for name in SETTINGS:
        if getattr(state, name) is not None:
            result[name] = getattr(state, name)
    if state.lighting:
        result["lighting"] = {k: list(v) if isinstance(v, tuple) else v for k, v in state.lighting.items()}
    if len(set(state.zone_colors.values())) > 1:
        result["zone_colors"] = {str(led): list(color) for led, color in state.zone_colors.items()}
    result["buttons"] = {str(slot): vars(binding).copy() for slot, binding in state.buttons.items() if binding}
    return result


def _whole(value, low, high):
    return type(value) is int and low <= value <= high


def _color(value):
    return tuple(value) if isinstance(value, list) and len(value) == 3 and all(_whole(v, 0, 255) for v in value) else None


def binding_from_json(data, profile):
    if not isinstance(data, dict) or data.get("kind") not in KINDS or type(data.get("turbo")) is not bool:
        return None
    clutch = data.get("clutch_dpi", DEFAULT_CLUTCH_DPI)  # not in files saved by version 0.1
    in_range = _whole(data.get("hid_key"), 4, 231) and _whole(data.get("modifiers"), 0, 255) and _whole(data.get("turbo_rate"), 1, 255)
    if not in_range or not _whole(clutch, 100, profile.max_dpi):
        return None
    return Binding(data["kind"], data["hid_key"], data["modifiers"], data["turbo"], data["turbo_rate"], clutch)


def checked_snapshot(saved, profile):
    """Keep only values that are valid for this device. The settings file can be edited or damaged,
    and what is in it gets written to hardware."""
    saved = saved if isinstance(saved, dict) else {}
    result = {}
    stages = saved.get("stages")
    ys = saved.get("stages_y", stages) if profile.xy else stages

    def valid(values):
        return isinstance(values, list) and 1 <= len(values) <= 5 and all(_whole(v, 100, profile.max_dpi) for v in values)

    if profile.dpi and valid(stages) and valid(ys) and len(stages) == len(ys) and _whole(saved.get("active"), 0, len(stages) - 1):
        result.update(stages=list(zip(stages, ys)), active=saved["active"])
    for name, limits in SETTINGS.items():
        value = saved.get(name)
        if name in ("scroll_acceleration", "scroll_smart_reel"):
            valid_value = type(value) is bool
        else:
            valid_value = type(value) is int and (value in profile.poll_rates if limits is None else limits[0] <= value <= limits[1])
        if valid_value:
            result[name] = value
    lighting = saved.get("lighting")
    if isinstance(lighting, dict) and lighting.get("kind") in profile.lighting_effects:
        effect = {"kind": lighting["kind"]}
        for name in ("primary", "secondary"):
            if _color(lighting.get(name)):
                effect[name] = _color(lighting[name])
        for name, high in (("wave_direction", 2), ("reactive_speed", 4)):
            if _whole(lighting.get(name), 1, high):
                effect[name] = lighting[name]
        result["lighting"] = effect
    zones = saved.get("zone_colors")
    if isinstance(zones, dict) and result.get("lighting", {}).get("kind") == "static":
        colors = {led: _color(zones.get(str(led))) for led in profile.led_ids}
        if all(colors.values()):
            result["zone_colors"] = colors
    buttons = saved.get("buttons")
    result["buttons"] = {}
    for button in profile.buttons if isinstance(buttons, dict) else ():
        binding = binding_from_json(buttons.get(str(button.slot)), profile)
        if binding and binding.kind in available_kinds(button.slot, profile):
            result["buttons"][button.slot] = binding
    return result
