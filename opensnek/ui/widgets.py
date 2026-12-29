"""Small building blocks shared by the main window and the quick panel."""

from functools import lru_cache
from pathlib import Path

from gi.repository import Adw, Gdk, GdkPixbuf, Graphene, Gtk, Pango

from ..profiles import dpi_to_position, marker_label, position_to_dpi, slider_markers

RESOURCES = Path(__file__).resolve().parent.parent / "resources"


def label(text="", *classes, **properties):
    properties.setdefault("xalign", 0)
    return Gtk.Label(label=text, css_classes=list(classes), **properties)


def wrapped(text, *classes):
    return label(text, *classes, wrap=True, wrap_mode=Pango.WrapMode.WORD_CHAR, hexpand=True)


def box(vertical=False, spacing=0, children=(), classes=(), **properties):
    orientation = Gtk.Orientation.VERTICAL if vertical else Gtk.Orientation.HORIZONTAL
    widget = Gtk.Box(orientation=orientation, spacing=spacing, css_classes=list(classes), **properties)
    for child in children:
        widget.append(child)
    return widget


def spacer():
    return Gtk.Box(hexpand=True)


def clear(container):
    while child := container.get_first_child():
        container.remove(child)


def button(content, on_click, *classes, tooltip=None, **properties):
    widget = Gtk.Button(css_classes=list(classes), valign=Gtk.Align.CENTER, tooltip_text=tooltip, **properties)
    if isinstance(content, str):
        widget.set_label(content)
    else:
        widget.set_child(content)
    widget.connect("clicked", lambda _: on_click())
    return widget


# Drawn here because desktop icon themes differ in which symbolic icons they have. 16x16, stroked.
ICONS = {
    "sidebar": '<rect x="1.5" y="2.5" width="13" height="11" rx="2"/><path d="M6 2.5v11M3.3 5h1M3.3 7h1M3.3 9h1"/>',
    "gear": '<circle cx="8" cy="8" r="2.2"/><circle cx="8" cy="8" r="4.9"/><path d="M8 1v2.1M8 12.9V15M1 8h2.1M12.9 8H15M3.05 3.05l1.5 1.5M11.45 11.45l1.5 1.5M12.95 3.05l-1.5 1.5M4.55 11.45l-1.5 1.5"/>',
    "minus": '<path stroke-width="2.4" d="M3 8h10"/>',
    "plus": '<path stroke-width="2.4" d="M3 8h10M8 3v10"/>',
    "radio-off": '<circle cx="8" cy="8" r="6"/>',
    "radio-on": '<circle cx="8" cy="8" r="6"/><circle cx="8" cy="8" r="3.4" fill="currentColor" stroke="none"/>',
    "moon": '<path d="M13.5 9.8A6 6 0 0 1 6.2 2.5a6 6 0 1 0 7.3 7.3z"/>',
    "activity": '<path d="M1 8.5h3l1.8-5 3 9.5 2.2-7 1 2.5h3"/>',
    "chip": '<rect x="4" y="4" width="8" height="8" rx="1" fill="currentColor"/><path d="M6 1.8V4M10 1.8V4M6 12v2.2M10 12v2.2M1.8 6H4M1.8 10H4M12 6h2.2M12 10h2.2"/>',
    "up": '<path stroke-width="1.8" d="M3 10.5l5-5 5 5"/>',
    "down": '<path stroke-width="1.8" d="M3 5.5l5 5 5-5"/>',
    "windows": '<rect x="1.5" y="2.5" width="9.5" height="7.5" rx="1.5"/><path d="M5 12.8c.3.5.8.7 1.4.7h6.1a2 2 0 0 0 2-2V7.4c0-.7-.4-1.2-1-1.5"/>',
    "power": '<path d="M8 1.8v6M4.6 3.8a5.6 5.6 0 1 0 6.8 0"/>',
    "check": '<circle cx="8" cy="8" r="6.2"/><path d="M5.2 8.2l2 2 3.6-4.2"/>',
    "keyboard": '<rect x="1" y="4" width="14" height="8.5" rx="1.6"/><path d="M3.6 6.7h.01M6.2 6.7h.01M8.8 6.7h.01M11.4 6.7h.01M3.6 9.8h.01M12.4 9.8h.01M6 9.8h4"/>',
    "dock": '<path d="M3.5 7.5h9l1.8 4.6a1 1 0 0 1-1 1.4H2.7a1 1 0 0 1-1-1.4z"/><path d="M5.5 7.5a2.5 2.5 0 0 1 5 0M6 10.7h4"/>',
    "wheel": '<rect x="5" y="1.5" width="6" height="13" rx="3"/><path d="M8 4v3M6.8 10.5L8 11.7l1.2-1.2"/>',
    "pencil": '<path d="M2.5 13.5l.8-3.2 7.6-7.6a1.3 1.3 0 0 1 1.9 0l.5.5a1.3 1.3 0 0 1 0 1.9l-7.6 7.6zM9.6 4l2.4 2.4"/>',
    "trash": '<path d="M2.5 4.5h11M6 4.5v-2h4v2M4 4.5l.7 9h6.6l.7-9M6.8 7v4M9.2 7v4"/>',
}


def icon(name, size=16, color="#ffffff"):
    return Gtk.Image(paintable=icon_texture(name, size, color), pixel_size=size)


def icon_texture(name, size=16, color="#ffffff"):
    return _svg_texture(f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16" fill="none" stroke="currentColor" '
                        f'stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round">{ICONS[name]}</svg>', size, size, color)


def battery_icon(percent, charging, size, color):
    bolt = '<path d="M13.6 2.2l-4.4 6h3.4l-1.2 5.6 4.8-6.6h-3.6z" fill="#30D158" stroke="#10151a" stroke-width=".7"/>' if charging else ""
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 26 16"><rect x="1" y="3" width="21" height="10" rx="3" fill="none" '
           f'stroke="currentColor" stroke-width="1.2"/><rect x="2.8" y="4.8" width="{17.4 * percent / 100:.2f}" height="6.4" rx="1.6" '
           f'fill="currentColor"/><path d="M24 6.3v3.4" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>{bolt}</svg>')
    width = round(size * 26 / 16)
    return Gtk.Image(paintable=_svg_texture(svg, width, size, color), pixel_size=width, valign=Gtk.Align.CENTER)


@lru_cache(maxsize=256)
def _svg_texture(svg, width, height, color):
    loader = GdkPixbuf.PixbufLoader()
    loader.set_size(width * 2, height * 2)  # sharp on scaled displays
    loader.write(svg.replace("currentColor", color).encode())
    loader.close()
    return Gdk.Texture.new_for_pixbuf(loader.get_pixbuf())


@lru_cache(maxsize=None)
def _mouse_svg(name):
    return (RESOURCES / "MouseBindings" / f"{name}.svg").read_text()


def mouse_icon(name, size=24):
    """OpenSnek's drawing of a mouse with one part highlighted."""
    return Gtk.Image(paintable=_svg_texture(_mouse_svg(name), size, size, "#ffffff"), pixel_size=size)


def slider(low, high, value, on_change, step=1.0, **properties):
    """A slider that only reports changes made by the user."""
    scale = Gtk.Scale(css_classes=["snek"], draw_value=False, hexpand=True, valign=Gtk.Align.CENTER,
                      adjustment=Gtk.Adjustment(lower=low, upper=high, value=value, step_increment=step, page_increment=step * 5), **properties)
    # Scrolling the page with the pointer over a slider must not change the mouse's settings.
    controllers = scale.observe_controllers()
    for controller in [controllers.get_item(i) for i in range(controllers.get_n_items())]:
        if isinstance(controller, Gtk.EventControllerScroll):
            scale.remove_controller(controller)

    def changed(_scale, _scroll, new):
        on_change(max(low, min(high, new)))
        return False

    scale.connect("change-value", changed)
    return scale


class Markers(Gtk.Widget):
    """The 100 / 2K / 10K scale under a DPI slider."""

    __gtype_name__ = "SnekMarkers"

    def __init__(self, maximum):
        super().__init__(css_classes=["markers"], can_target=False, hexpand=True)
        self.maximum = maximum

    def do_measure(self, orientation, _for_size):
        size = 22 if orientation == Gtk.Orientation.VERTICAL else 120
        return size, size, -1, -1

    def do_snapshot(self, snapshot):
        width, color = self.get_width(), self.get_color()
        right_edge = width + 1
        for value in reversed(slider_markers(self.maximum)):
            layout = self.create_pango_layout(marker_label(value))
            text_width = layout.get_pixel_size()[0]
            x = max(14, min(width - 14, width * dpi_to_position(value, self.maximum)))
            snapshot.append_color(color, Graphene.Rect().init(x - 0.75, 0, 1.5, 7))
            left = max(0, min(width - text_width, x - text_width / 2))
            if left + text_width < right_edge:  # skip a label that would overlap its neighbour
                snapshot.save()
                snapshot.translate(Graphene.Point().init(left, 8))
                snapshot.append_layout(layout, color)
                snapshot.restore()
                right_edge = left - 2


def dpi_slider(maximum, value, on_change):
    def changed(position):
        dpi = position_to_dpi(position, maximum)
        if dpi != changed.last:
            changed.last = dpi
            on_change(dpi)

    changed.last = value
    scale = slider(0, 1, dpi_to_position(value, maximum), changed, step=0.01)
    column = box(True, 0, [scale, Markers(maximum)])
    column.set_dpi = lambda dpi: (setattr(changed, "last", dpi), scale.set_value(dpi_to_position(dpi, maximum)))
    return column


def segmented(options, active, on_change):
    """options: [(value, label)]"""
    if not hasattr(Adw, "ToggleGroup"):  # libadwaita before 1.7
        return _linked_buttons(options, active, on_change)
    group = Adw.ToggleGroup(css_classes=["segmented"], valign=Gtk.Align.CENTER)
    for value, text in options:
        group.add(Adw.Toggle(name=str(value), label=text))
    group.set_active_name(str(active))
    values = {str(value): value for value, _ in options}
    group.connect("notify::active-name", lambda g, _: g.get_active_name() in values and on_change(values[g.get_active_name()]))
    return group


def _linked_buttons(options, active, on_change):
    """What `segmented` shows where libadwaita has no toggle group yet."""
    row, first = box(classes=["segmented"], valign=Gtk.Align.CENTER), None
    for value, text in options:
        toggle = Gtk.ToggleButton(label=text, group=first, active=value == active, hexpand=True, css_classes=["flat"])
        toggle.connect("toggled", lambda t, v=value: t.get_active() and on_change(v))
        first = first or toggle
        row.append(toggle)
    return row


def spinner(size):
    if hasattr(Adw, "Spinner"):  # libadwaita 1.6
        return Adw.Spinner(width_request=size, height_request=size)
    return Gtk.Spinner(spinning=True, width_request=size, height_request=size, halign=Gtk.Align.CENTER)


def dropdown(options, active, on_change):
    values = [value for value, _ in options]
    widget = Gtk.DropDown.new_from_strings([text for _, text in options])
    widget.set_valign(Gtk.Align.CENTER)
    if active in values:
        widget.set_selected(values.index(active))
    widget.connect("notify::selected", lambda w, _: on_change(values[w.get_selected()]))
    return widget


def switch(active, on_change):
    widget = Gtk.Switch(active=active, valign=Gtk.Align.CENTER)
    widget.connect("notify::active", lambda w, _: on_change(w.get_active()))
    return widget


def card(title, *children):
    return box(True, 10, [label(title, "card-title"), *children], ["card"])


def group(title, rows):
    body = box(True, 0, classes=["group"])
    for i, row in enumerate(rows):
        if i:
            body.append(Gtk.Separator())
        body.append(row)
    return box(True, 6, [label(title, "group-title"), body])


def battery(percent, charging, low, small=False):
    percent = max(0, min(100, percent))
    classes = ["battery"] + (["small"] if small else []) + (["low"] if low else [])
    picture = battery_icon(percent, charging, 14 if small else 26, "#FF5C63" if low else "#ffffff")
    picture.set_tooltip_text("Charging" if charging else "Battery")
    return box(False, 6, [picture, label(f"{percent}%")], classes, valign=Gtk.Align.CENTER)


class DynamicStyle:
    """CSS for one widget that changes at run time, such as a colour the user picks."""

    _count = 0

    def __init__(self, widget):
        DynamicStyle._count += 1
        self.name = f"dyn{DynamicStyle._count}"
        self.provider = Gtk.CssProvider()
        widget.add_css_class(self.name)
        display = widget.get_display()
        Gtk.StyleContext.add_provider_for_display(display, self.provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1)
        widget.connect("destroy", lambda _: Gtk.StyleContext.remove_provider_for_display(display, self.provider))

    def set(self, css):
        """`&` stands for the widget."""
        self.provider.load_from_string(css.replace("&", f".{self.name}"))


def hex_color(rgb):
    return "#%02X%02X%02X" % tuple(rgb)


STAGE_COLORS = ["#FF6B61", "#5BEB7E", "#4FA7FF", "#36F0E8", "#FFE35A"]
SWATCHES = [(255, 0, 0), (0, 255, 0), (0, 0, 255), (255, 255, 0), (0, 255, 255), (255, 0, 255), (255, 255, 255), (255, 128, 0)]


def color_orb(rgb, on_change):
    """Round colour button opening presets, RGB sliders and the hex value."""
    current = list(rgb)
    orb = Gtk.MenuButton(css_classes=["orb"], valign=Gtk.Align.CENTER, tooltip_text="Choose a colour")
    orb.set_child(Gtk.Box())
    style = DynamicStyle(orb)
    entry = Gtk.Entry(max_length=7, width_chars=9, css_classes=["mono"])
    sliders = []

    def show():
        style.set(f"& > button {{ background: {hex_color(current)}; box-shadow: 0 0 6px alpha({hex_color(current)}, 0.45); }}")
        entry.set_text(hex_color(current))
        for channel, scale in enumerate(sliders):
            scale.set_value(current[channel])

    def choose(new):
        current[:] = new
        show()
        on_change(tuple(current))

    def channel_changed(channel):
        def changed(value):
            new = list(current)
            new[channel] = int(round(value))
            if new != current:
                choose(new)
        return changed

    def typed(_entry):
        text = entry.get_text().strip().lstrip("#")
        if len(text) == 6 and all(c in "0123456789abcdefABCDEF" for c in text):
            choose([int(text[i:i + 2], 16) for i in (0, 2, 4)])
        else:
            show()

    entry.connect("activate", typed)
    presets = box(False, 8)
    for swatch in SWATCHES:
        preset = button(Gtk.Box(), lambda s=swatch: choose(s), "swatch", tooltip=hex_color(swatch))
        DynamicStyle(preset).set(f"& {{ background: {hex_color(swatch)}; }}")
        presets.append(preset)
    rows = [label("Presets", "group-title"), presets]
    for channel, name in enumerate("RGB"):
        sliders.append(slider(0, 255, current[channel], channel_changed(channel)))
        rows.append(box(False, 8, [label(name, "mono"), sliders[-1]]))
    rows.append(entry)
    orb.set_popover(Gtk.Popover(child=box(True, 8, rows, margin_top=6, margin_bottom=6, margin_start=6, margin_end=6, width_request=260)))
    show()
    return orb
