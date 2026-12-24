"""Animated lighting drawn by the app. Port of SoftwareLighting.swift.

`render` turns an effect and a moment in time into one colour per light."""

from dataclasses import dataclass, replace
from math import floor, pi, sin

MAX_COLORS = 8
BITS = 0xFFFFFFFFFFFFFFFF


@dataclass(frozen=True)
class Preset:
    name: str
    palette: tuple
    max_colors: int = MAX_COLORS
    pace: float = 1.0


PRESETS = {
    "flame": Preset("Flame", ((48, 0, 0), (255, 48, 0), (255, 176, 28))),
    "scrolling_rainbow": Preset("Scrolling Rainbow", ((255, 0, 64), (255, 140, 0), (255, 235, 0), (20, 220, 80), (0, 190, 255), (130, 80, 255)), pace=3.0),
    "comet_chase": Preset("Comet Chase", ((30, 190, 255), (120, 72, 255), (255, 255, 255))),
    "night_rider": Preset("Night Rider", ((255, 0, 0),), max_colors=1),
    "aurora": Preset("Aurora", ((38, 214, 126), (20, 210, 220), (96, 96, 255), (228, 94, 255))),
    "jellybeans": Preset("Jellybeans", ((255, 20, 96), (255, 112, 0), (255, 232, 0), (46, 230, 54), (0, 220, 255), (0, 92, 255), (144, 48, 255), (255, 56, 228))),
    "battery_meter": Preset("Battery Meter", ((255, 0, 0), (255, 255, 0), (255, 255, 255)), max_colors=3),
}


def available_presets(profile):
    return [key for key in PRESETS if profile.frame_lights and (key != "battery_meter" or profile.battery_meter)]


@dataclass(frozen=True)
class Effect:
    preset: str = "flame"
    speed: float = 1.0
    palette: tuple = PRESETS["flame"].palette
    low: int = 15      # battery meter: below this the first colour blinks
    medium: int = 30   # and below this the second colour shows

    @classmethod
    def of(cls, preset):
        return cls(preset, palette=PRESETS[preset].palette)

    def changed(self, **changes):
        """With other values, kept within limits."""
        effect = replace(self, **changes)
        low = max(1, min(98, int(effect.low)))
        limit = PRESETS[effect.preset].max_colors
        return replace(effect, speed=max(0.0, min(2.0, float(effect.speed))), low=low, medium=max(low + 1, min(99, int(effect.medium))),
                       palette=tuple(tuple(color) for color in effect.palette[:limit]) or PRESETS[effect.preset].palette)

    def as_json(self):
        return {"preset": self.preset, "speed": self.speed, "palette": [list(color) for color in self.palette], "low": self.low, "medium": self.medium}


def effect_from_json(data, profile):
    """The saved effect, or the first one. The file can be edited or damaged."""
    presets = available_presets(profile)
    if not isinstance(data, dict) or data.get("preset") not in presets:
        return Effect.of(presets[0])
    effect, changes, palette = Effect.of(data["preset"]), {}, data.get("palette")
    if type(data.get("speed")) in (int, float) and 0 <= data["speed"] <= 2:
        changes["speed"] = data["speed"]
    changes.update({name: data[name] for name in ("low", "medium") if type(data.get(name)) is int and 1 <= data[name] <= 99})
    if isinstance(palette, list) and palette and all(isinstance(c, list) and len(c) == 3 and all(type(v) is int and 0 <= v <= 255 for v in c) for c in palette):
        changes["palette"] = palette
    return effect.changed(**changes)


def render(effect, count, seconds, battery=None):
    """The colour of each of `count` lights, `seconds` after the effect started."""
    if effect.preset == "battery_meter":
        return tuple(_battery_meter(effect, i, count, seconds, battery) for i in range(count))
    time = max(0.0, seconds) * effect.speed * PRESETS[effect.preset].pace
    draw = globals()["_" + effect.preset]
    return tuple(draw(effect.palette, i, count, time) for i in range(count))


# -- effects. The first two lights of a mouse are its logo and wheel, the rest a strip around it.


def _flame(palette, index, count, time):
    seed = index + 1
    position = index / (count - 1) if count > 1 else 0.0
    slow = _smooth_random(time, 1.9 + 1.8 * _hash_unit(seed * 0x9E3779B9), seed * 0x27D4EB2D)
    mid = _smooth_random(time, 4.0 + 3.3 * _hash_unit(seed * 0x85EBCA6B), seed * 0x165667B1)
    fast = _smooth_random(time, 8.0 + 7.5 * _hash_unit(seed * 0xC2B2AE35), seed * 0xD3A2646C)
    pulse = 0.5 + 0.5 * sin(time * (5.0 + 3.0 * _hash_unit(seed * 0x94D049BB)) + _hash_unit(seed) * pi * 2)
    flicker = 0.18 + 0.34 * slow + 0.24 * mid + 0.18 * fast + 0.06 * pulse
    heat = max(0.0, min(1.0, flicker * (0.82 + 0.28 * position)))
    return _scaled(_sample(palette, heat), 0.65 if index <= 1 else 1.0)


def _scrolling_rainbow(palette, index, count, time):
    return _scaled(_sample(palette, index / count - _fraction(time * 0.18), cyclic=True), 0.95)


def _comet_chase(palette, index, count, time):
    apart = abs(index - time * 4.8) % count
    glow = max(0.0, 1.0 - min(apart, count - apart) / 4.0)
    core = 0.25 + 0.20 * sin(time * 6.0) if index <= 1 else 0.0
    return _scaled(_sample(palette, time * 0.16, cyclic=True), max(core, glow ** 2.2))


def _aurora(palette, index, count, time):
    position = index / (count - 1) if count > 1 else 0.0
    wave_a = 0.5 + 0.5 * sin(time * 1.4 + position * pi * 4)
    wave_b = 0.5 + 0.5 * sin(time * 0.9 - position * pi * 6)
    return _scaled(_sample(palette, wave_a, cyclic=True), 0.35 + 0.55 * wave_b)


def _night_rider(palette, index, count, time):
    first = 2 if count > 2 else 0
    if index < first:
        return _scaled(palette[0], 0.18 + 0.46 * (0.5 + 0.5 * sin(time * 1.1 - pi / 2)))
    last = count - first - 1
    head = time * 4.0 % (last * 2) if last else 0.0
    distance = abs(index - first - (head if head <= last else last * 2 - head))
    return _scaled(palette[0], max(0.0, 1.0 - distance / 0.85, max(0.0, 1.0 - distance / 3.0) ** 2.4 * 0.28))


def _jellybeans(palette, index, count, time):
    def last_change(tick):
        return next((t for t in range(tick, 0, -1) if _hash(t + 0xA24BAED4963EE407) % count == index), None)

    def slot(tick):
        return _hash(tick * 0xBF58476D1CE4E5B9 + index + 1) % len(palette)

    changed = last_change(floor(time * 7.0))
    previous = last_change(changed - 1) if changed else None
    before = slot(previous) if previous else _hash((index + 1) * 0x9E3779B97F4A7C15) % len(palette)
    now = slot(changed) if changed else before
    if changed and now == before:
        now = (now + 1) % len(palette)
    return _scaled(palette[now], 0.95)


# Share of the strip lit at each charge. Half full looks centred at 4.5 of the 12 lights.
METER = ((0.0, 0.0), (0.2, 0.2), (0.5, 4.5 / 12), (1.0, 1.0))


def _battery_meter(effect, index, count, time, battery):
    first = 2 if count > 2 else 0
    if index < first:
        return (255, 255, 255)
    if battery is None:
        return (0, 0, 0)
    percent, strip = max(0, min(100, battery)), count - first
    colors = effect.palette + ((255, 0, 0), (255, 255, 0), (255, 255, 255))[len(effect.palette):]
    color = colors[0 if percent < effect.low else 1 if percent < effect.medium else 2]
    if percent < effect.low and time % 1.0 >= 0.5:
        return (0, 0, 0)
    if count == 1:
        return color
    charge = percent / 100
    (c0, f0), (c1, f1) = next(pair for pair in zip(METER, METER[1:]) if charge <= pair[1][0])
    lit = (f0 + (f1 - f0) * (charge - c0) / (c1 - c0)) * strip
    return _scaled(color, max(0.0, min(1.0, lit - (index - first))))


# -- helpers


def _round(value):
    return floor(value + 0.5)


def _scaled(color, scale):
    return tuple(_round(max(0.0, min(255.0, value * scale))) for value in color)


def _fraction(value):
    part = value - floor(value)
    return 0.0 if part < 1e-12 or 1.0 - part < 1e-12 else part


def _sample(palette, position, cyclic=False):
    """The colour at 0 to 1 along the palette, blended between neighbours."""
    if len(palette) == 1:
        return palette[0]
    place = _fraction(position) * len(palette) if cyclic else max(0.0, min(1.0, position)) * (len(palette) - 1)
    lower, mix = palette[floor(place) % len(palette)], place - floor(place)
    upper = palette[(floor(place) + 1) % len(palette)]
    return tuple(_round(a + (b - a) * mix) for a, b in zip(lower, upper))


def _hash(value):
    value = (value + 0x9E3779B97F4A7C15) & BITS
    value = (value ^ value >> 30) * 0xBF58476D1CE4E5B9 & BITS
    value = (value ^ value >> 27) * 0x94D049BB133111EB & BITS
    return value ^ value >> 31


def _hash_unit(seed):
    return (_hash(seed & BITS) & 0xFFFFFF) / 0xFFFFFF


def _smooth_random(time, rate, seed):
    place = time * rate
    x = place - floor(place)
    a, b = _hash_unit(seed + floor(place)), _hash_unit(seed + floor(place) + 1)
    return a + (b - a) * x * x * (3.0 - 2.0 * x)
