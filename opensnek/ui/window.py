"""The main window: device sidebar, overview bar and setting cards."""

from gi.repository import Adw, GLib, Gtk

from .. import RELEASES_URL, UPSTREAM_COMMIT, __version__, keys
from ..bindings import KINDS, turbo_to_presses
from ..effects import PRESETS, available_presets
from ..onboard import BASE, NAME_LENGTH, checked_name
from ..profiles import ALL_PROFILES, MAX_STAGES, threshold_percent
from ..protocol import LIGHTING_EFFECTS
from .binding_dialog import BindingDialog
from .widgets import (STAGE_COLORS, DynamicStyle, battery, battery_icon, box, button, card, clear, color_orb, dpi_slider, dropdown, group, hex_color,
                      icon, icon_texture, label, mouse_icon, segmented, slider, spacer, spinner, switch, wrapped)

UDEV_COMMAND = "sudo install -Dm644 {path} /etc/udev/rules.d/70-opensnek.rules && sudo udevadm control --reload && sudo udevadm trigger --subsystem-match=hidraw --action=add"


FORM_ICONS = {"keyboard": "keyboard", "keypad": "keyboard", "accessory": "dock"}
ONBOARD_COLORS = ["#FFFFFF", "#FF3B30", "#34C759", "#0A84FF", "#36F0E8"]  # lights beside the mouse's profile button


def form_icon(device, size):
    """A mouse unless the device is something else."""
    name = FORM_ICONS.get(device.profile.form) if device and device.profile else None
    return icon(name, size) if name else mouse_icon("mouse", size)


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app, controller, desktop, rule_path):
        super().__init__(application=app, title="OpenSnek", default_width=1240, default_height=880, css_classes=["opensnek"])
        self.set_size_request(480, 420)
        self.controller, self.desktop, self.rule_path = controller, desktop, rule_path
        self.lighting_open = False
        self.showing_settings = False
        self.split_stages = set()  # stages whose horizontal and vertical DPI are shown apart
        self.zones_apart = False
        self.shown_device = None
        self.advanced = False      # which half of the lighting card is open
        self.refresh_effect = self.busy_toast = None
        self.dpi_slot = self.battery_slot = self.buttons_slot = None

        self.sidebar = box(True, 10, margin_top=10, margin_bottom=10, margin_start=10, margin_end=10)
        sidebar = box(True, 0, [self._drag_strip(Gtk.PackType.START), self.sidebar], ["sidebar"], width_request=236)
        self.detail = box(True, 18, margin_start=20, margin_end=20, margin_bottom=18)
        clamp = Adw.Clamp(child=self.detail, maximum_size=1180, tightening_threshold=1100)
        self.scroller = Gtk.ScrolledWindow(child=clamp, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self.toasts = Adw.ToastOverlay(child=self.scroller, hexpand=True, vexpand=True)
        content = box(True, 0, [self._drag_strip(Gtk.PackType.END), self.toasts], hexpand=True)
        self.split = Adw.OverlaySplitView(sidebar=sidebar, content=content, min_sidebar_width=248, max_sidebar_width=248)
        self.set_content(self.split)

        self.columns = box(False, 14, homogeneous=True)
        narrow = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 1080px"))
        narrow.add_setter(self.columns, "orientation", Gtk.Orientation.VERTICAL)
        narrow.add_setter(self.columns, "homogeneous", False)
        self.add_breakpoint(narrow)
        smallest = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 720px"))
        smallest.add_setter(self.columns, "orientation", Gtk.Orientation.VERTICAL)
        smallest.add_setter(self.columns, "homogeneous", False)
        smallest.add_setter(self.split, "collapsed", True)
        self.add_breakpoint(smallest)

        controller.listen(self._changed)
        self.rebuild()

    def _drag_strip(self, side):
        strip = box(False, 6, margin_top=8, margin_start=8, margin_end=8, height_request=28)
        controls = Gtk.WindowControls(side=side)
        if side == Gtk.PackType.START:
            strip.append(controls)
        else:
            strip.append(button(icon("sidebar"), lambda: self.split.set_show_sidebar(not self.split.get_show_sidebar()), "flat", tooltip="Show or hide the sidebar"))
            strip.append(spacer())
            strip.append(controls)
        return Gtk.WindowHandle(child=strip)

    # -- updates

    def _changed(self, event, detail):
        if event == "state":
            self.rebuild()
        elif event == "devices":
            self._build_sidebar()
        elif event == "error":
            self._say(detail)
        elif event == "busy":
            if self.busy_toast:
                self.busy_toast.dismiss()
            self.busy_toast = self._say(detail, 0) if detail else None
        elif event == "effect":
            if self.refresh_effect:
                self.refresh_effect()
        elif self.controller.state and not self.showing_settings:
            if event == "dpi":
                self._fill(self.dpi_slot, self._dpi_card())
            elif event == "battery":
                self._fill(self.battery_slot, self._battery())
            elif event == "buttons":
                self._fill(self.buttons_slot, self._buttons_card())

    def _say(self, text, seconds=5):
        toast = Adw.Toast(title=GLib.markup_escape_text(text), timeout=seconds)
        self.toasts.add_toast(toast)
        return toast

    @staticmethod
    def _fill(slot, widget):
        if slot is not None:
            clear(slot)
            slot.append(widget)

    def rebuild(self):
        position = self.scroller.get_vadjustment().get_value()
        if self.controller.device != self.shown_device:
            self.shown_device, self.zones_apart, position = self.controller.device, False, 0
            self.split_stages.clear()
            if self.shown_device and self.shown_device.profile:
                self.advanced = self.controller.effect_running or self.controller.effect_on_connect
        self.refresh_effect = None
        self._build_sidebar()
        clear(self.detail)
        clear(self.columns)
        if self.showing_settings:
            self._build_settings()
        elif self.controller.device is None:
            self._build_empty()
        elif self.controller.state is not None and self.controller.status == "ready":
            self._build_device()
        else:
            self._build_unavailable()
        GLib.idle_add(lambda: self.scroller.get_vadjustment().set_value(position) and False)

    def show_settings(self, on=True):
        self.showing_settings = on
        self.rebuild()

    # -- sidebar

    def _build_sidebar(self):
        clear(self.sidebar)
        self.sidebar.append(box(False, 8, [label("OpenSnek", "app-title"), spacer(),
                                           button(icon("gear"), lambda: self.show_settings(not self.showing_settings), "flat", tooltip="Settings")]))
        self.sidebar.append(label("DEVICES", "caps"))
        if not self.controller.devices:
            self.sidebar.append(label("No supported device found", "hint"))
            return
        rows = box(True, 6, [self._device_row(device) for device in self.controller.devices])
        self.sidebar.append(Gtk.ScrolledWindow(child=rows, hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True))

    def _device_row(self, device):
        name = label(device.name, wrap=True, hexpand=True, max_width_chars=16)
        bluetooth = device.connection == "Bluetooth"
        transport = label("BT" if bluetooth else "USB", "transport", *(["bluetooth"] if bluetooth else []), xalign=0.5, valign=Gtk.Align.CENTER, tooltip_text=device.connection)
        chosen = device == self.controller.device and not self.showing_settings

        def show():
            self.showing_settings = False
            if device == self.controller.device:
                self.rebuild()
            else:
                self.controller.select(device)

        return button(box(False, 6, [form_icon(device, 22), name, transport]), show, "device-row", *([] if chosen else ["inactive"]))

    # -- pages

    def _overview(self, status, dot, with_state=False):
        device = self.controller.device
        title = label(device.name, "device-title", wrap=True, hexpand=True)
        top = box(False, 12, [title])
        if with_state:
            self.battery_slot = box(valign=Gtk.Align.CENTER)
            if self.controller.state.battery is not None:
                self.battery_slot.append(self._battery())
            top.append(self.battery_slot)
        dot = box(classes=["dot", dot] if dot else ["dot"], valign=Gtk.Align.CENTER)
        bluetooth = device.connection == "Bluetooth"
        pill = label(device.connection, "pill", *(["bluetooth"] if bluetooth else []), valign=Gtk.Align.CENTER)
        line = box(False, 10, [pill, box(False, 7, [dot, label(status)], ["badge"], valign=Gtk.Align.CENTER)])
        if with_state:
            line.append(spacer())
            if self.controller.state.onboard_names:
                line.append(self._onboard_menu())
            line.append(label("Profile", "caps"))
            line.append(self._profile_menu())
        return box(True, 12, [top, line, box(classes=["rule"])])

    def _battery(self):
        s = self.controller.state
        low = not s.charging and s.low_battery_raw is not None and s.battery <= threshold_percent(s.low_battery_raw)
        return battery(s.battery, s.charging, low)

    def _build_empty(self):
        names = box(True, 3, [label(name, xalign=0.5) for name in dict.fromkeys(p.name for p in ALL_PROFILES)], margin_top=6, margin_bottom=6, margin_start=10, margin_end=10)
        scroller = Gtk.ScrolledWindow(child=names, max_content_height=360, propagate_natural_height=True, propagate_natural_width=True, hscrollbar_policy=Gtk.PolicyType.NEVER)
        supported = Gtk.MenuButton(label="Supported devices", css_classes=["soft"], halign=Gtk.Align.CENTER, popover=Gtk.Popover(child=scroller))
        self.detail.append(box(True, 14, [
            mouse_icon("mouse", 72), label("Connect a device", "device-title", xalign=0.5),
            label("Plug in its cable or USB receiver, or pair it in your Bluetooth settings.\nA sleeping Bluetooth mouse shows up again when you move it.", "hint", xalign=0.5, justify=Gtk.Justification.CENTER),
            supported], valign=Gtk.Align.CENTER, vexpand=True, margin_top=160))

    def _build_unavailable(self):
        status = self.controller.status
        if status == "loading":
            self.detail.append(self._overview("Connecting", "warn"))
            self.detail.append(box(True, 14, [spinner(36), label(f"Loading {self.controller.device.name}", "card-title", xalign=0.5),
                                              label("Reading device settings and preparing controls.", "hint", xalign=0.5)], ["card"], margin_top=8))
        elif status == "permission" and self.controller.device.connection == "Bluetooth":
            self.detail.append(self._overview("Permission needed", "warn"))
            self.detail.append(card("Bluetooth is restricted", wrapped("This computer does not let your user account use Bluetooth devices, so OpenSnek cannot read this one.", "strong"),
                                    wrapped("On some Linux systems you need to be in the group called bluetooth or lp. The person who manages this computer can add you.", "hint")))
        elif status == "permission":
            self.detail.append(self._overview("Permission needed", "warn"))
            command = UDEV_COMMAND.format(path=GLib.shell_quote(str(self.rule_path)))
            text = Gtk.Label(label=command, selectable=True, wrap=True, xalign=0, css_classes=["mono"], hexpand=True)

            def copy():
                self.get_clipboard().set(command)
                self.toasts.add_toast(Adw.Toast(title="Command copied"))

            self.detail.append(card(
                "One-time setup", wrapped("Linux only lets administrators change this device's settings. This command adds a rule that lets the person logged in at this computer do it, for the Razer models OpenSnek supports.", "strong"),
                wrapped("Other programs you run could then change those settings too. What you type stays closed to them, also on Razer keyboards.", "hint"),
                wrapped("Run it in a terminal. This page updates by itself afterwards.", "hint"), box(False, 0, [text], ["group", "setting-row"]), box(False, 8, [button("Copy command", copy, "soft")])))
        elif status == "asleep":
            self.detail.append(self._overview("Waiting for device", "warn"))
            text = ("The receiver is connected, but the mouse is not answering. Move it or click a button to wake it up, and check that it is switched to 2.4 GHz."
                    if self.controller.device.connection == "USB" else "The mouse is connected, but it is not answering over Bluetooth. Move it or click a button to wake it up.")
            if self.controller.device.profile.form != "mouse":
                text = "The device is connected, but it is not answering. Unplug it and plug it back in."
            self.detail.append(card("Waiting for device", wrapped(text, "strong")))
        else:
            self.detail.append(self._overview("Unsupported", "off"))
            self.detail.append(card("Limited Support", wrapped("This device is not supported by the Linux version yet, so OpenSnek will not send it anything.", "strong"),
                                    label(f"Vendor ID 0x1532\nProduct ID 0x{self.controller.device.product_id:04X}", "mono")))

    def _build_device(self):
        c, s = self.controller, self.controller.state
        self.detail.append(self._overview("Connected", None, with_state=True))
        profile = c.mouse.profile
        self.dpi_slot = box(True, children=[self._dpi_card()]) if s.stages else None
        self.buttons_slot = box(True, children=[self._buttons_card()]) if profile.buttons else None
        lighting = [self._lighting_card()] if profile.lighting_effects or s.brightness is not None else []
        left = [w for w in (self.dpi_slot, self._settings_card()) if w] or lighting
        right = [w for w in (*(lighting if left is not lighting else []), self.buttons_slot) if w]
        (left if right else right).append(self._on_connect_card())
        left, right = (box(True, 14, column, hexpand=True, valign=Gtk.Align.START) for column in (left, right))
        self.columns.append(left)
        self.columns.append(right)
        self.detail.append(self.columns)
        about = [f"{name} {value}" for name, value in (("Firmware", s.firmware), ("Serial", s.serial)) if value]
        if about:
            self.detail.append(label("  ·  ".join(about), "hint", xalign=0.5))
        if not profile.validated:
            self.detail.append(label("The OpenSnek project has only tried this model in part. Please report anything that looks wrong.", "hint", xalign=0.5, wrap=True))

    # -- DPI

    def _dpi_card(self):
        c, stages = self.controller, self.controller.state.stages
        count = len(stages.values)
        less = button(icon("minus", 12, "#1c2420"), lambda: c.set_stage_count(count - 1), "round", tooltip="Fewer stages", sensitive=count > 1)
        more = button(icon("plus", 12, "#1c2420"), lambda: c.set_stage_count(count + 1), "round", tooltip="More stages", sensitive=count < MAX_STAGES)
        rows = [self._stage_row(i, pair, count == 1 or i == stages.active, count) for i, pair in enumerate(stages.pairs)]
        return card("DPI Stages", box(False, 10, [label(f"Enabled stages: {count} / {MAX_STAGES}", "strong"), spacer(), less, more]), *rows)

    def _stage_row(self, index, pair, active, count):
        c, profile = self.controller, self.controller.mouse.profile
        if count == 1:
            pick = label("DPI", "strong")
        else:
            radio = icon("radio-on", 14, STAGE_COLORS[index]) if active else icon("radio-off", 14)
            pick = button(box(False, 8, [radio, label(f"Stage {index + 1}")]), lambda: c.select_stage(index), "stage-pick", tooltip="Use this stage now")
        apart = profile.xy and (index in self.split_stages or pair[0] != pair[1])
        head = box(False, 8, [pick, spacer()])
        if profile.xy:
            def split():
                if apart:
                    self.split_stages.discard(index)
                    if c.state.stages.pairs[index][0] != c.state.stages.pairs[index][1]:
                        c.set_stage_value(index, c.state.stages.pairs[index][0])
                else:
                    self.split_stages.add(index)
                self._fill(self.dpi_slot, self._dpi_card())

            head.append(button("X/Y", split, "soft", *(["on"] if apart else []), tooltip="Use one DPI for both directions" if apart else "Set horizontal and vertical DPI separately"))
        if not apart:
            entry, scale = self._dpi_editor(index, None)
            head.append(entry)
            rows = [head, scale]
        else:
            rows = [head]
            for axis in "xy":
                entry, scale = self._dpi_editor(index, axis)
                scale.set_hexpand(True)
                rows.append(box(False, 8, [label(axis.upper(), "strong", valign=Gtk.Align.START, margin_top=4, tooltip_text="Horizontal" if axis == "x" else "Vertical"), scale, entry]))
                entry.set_valign(Gtk.Align.START)
        return box(True, 2, rows, ["stage", f"s{index}"] + (["active"] if active else []))

    def _dpi_editor(self, index, axis):
        """The number field and slider for a stage, or for one direction of it."""
        c, maximum = self.controller, self.controller.mouse.profile.max_dpi

        def current():
            return c.state.stages.pairs[index][axis == "y"]

        entry = Gtk.Entry(text=str(current()), xalign=1, width_chars=6, max_width_chars=6, max_length=5, input_purpose=Gtk.InputPurpose.DIGITS, tooltip_text="Click to edit DPI")

        def drag(value):
            c.set_stage_value(index, value, axis)
            entry.set_text(str(value))

        def typed(*_):
            if c.state is None or index >= len(c.state.stages.pairs):
                return
            text = entry.get_text().strip()
            if text.isdigit() and int(text) != current():
                c.set_stage_value(index, int(text), axis)
            entry.set_text(str(current()))
            scale.set_dpi(current())

        scale = dpi_slider(maximum, current(), drag)
        entry.connect("activate", typed)
        focus = Gtk.EventControllerFocus()
        focus.connect("leave", typed)
        entry.add_controller(focus)
        return entry, scale

    # -- device settings

    def _settings_card(self):
        c, s = self.controller, self.controller.state

        def row(icon_name, title, *control):
            return box(False, 8, [icon(icon_name, 16, "#a9b0ae") if isinstance(icon_name, str) else icon_name, label(title), spacer(), *control], ["setting-row"])

        def slider_row(icon_name, title, low, high, value, step, describe, on_change):
            text = label(describe(value), xalign=1, width_chars=7)

            def changed(new):
                new = max(low, min(high, int(new / step + 0.5) * step))
                text.set_label(describe(new))
                on_change(new)

            scale = slider(low, high, value, changed, step=step)
            scale.set_hexpand(False)
            scale.set_size_request(150, -1)
            return row(icon_name, title, scale, text)

        groups = []
        power = []
        if s.sleep_timeout is not None:
            power.append(slider_row("moon", "Sleep timeout", 60, 900, s.sleep_timeout, 15, lambda v: f"{v // 60}m {v % 60:02d}s", lambda v: c.set_value("sleep_timeout", v)))
        if s.low_battery_raw is not None:
            power.append(slider_row(battery_icon(25, False, 11, "#a9b0ae"), "Low battery threshold", 0x0C, 0x3F, s.low_battery_raw, 1, lambda v: f"~{threshold_percent(v)}%", lambda v: c.set_value("low_battery_raw", v)))
        if power:
            groups.append(group("Power", power))
        if s.poll_rate is not None:
            rates = [(r, f"{r:,} Hz") for r in c.mouse.profile.poll_rates]
            groups.append(group("Performance", [row("activity", "Polling rate", segmented(rates, s.poll_rate, lambda v: c.set_value("poll_rate", v)))]))
        scrolling = []
        if s.scroll_mode is not None:
            scrolling.append(row("wheel", "Wheel mode", segmented([(0, "Tactile"), (1, "Free Spin")], s.scroll_mode, lambda v: c.set_value("scroll_mode", v))))
        for name, title in (("scroll_acceleration", "Scroll acceleration"), ("scroll_smart_reel", "Smart Reel")):
            if getattr(s, name) is not None:
                scrolling.append(row("wheel", title, switch(getattr(s, name), lambda v, n=name: c.set_value(n, v))))
        if scrolling:
            groups.append(group("Scrolling", scrolling))
        return card("Device Settings", box(True, 16, groups)) if groups else None

    def _on_connect_card(self):
        c = self.controller
        texts = {"device": "OpenSnek reads the current settings from the device when it connects and does not rewrite them automatically.",
                 "restore": "OpenSnek reapplies the last settings you changed here when this device connects."}
        current = c.prefs.get("on_connect", "device")
        hint = wrapped(texts[current], "hint")

        def changed(value):
            hint.set_label(texts[value])
            c.set_on_connect(value)

        choice = segmented([("device", "Use Device Settings"), ("restore", "Restore Last Profile")], current, changed)
        choice.set_hexpand(True)
        return card("On Connect", choice, hint)

    # -- lighting

    def _lighting_card(self):
        c, s = self.controller, self.controller.state
        effect = {"kind": "static", "primary": (0, 255, 0), "secondary": (0, 0, 255), "wave_direction": 1, "reactive_speed": 2, **(s.lighting or {})}
        profile, zones = c.mouse.profile, c.mouse.profile.zones
        zone_colors = dict(s.zone_colors)
        self.zones_apart = self.zones_apart or len(set(zone_colors.values())) > 1
        known = s.lighting is not None
        title = label("", "strong")
        dots = box(False, 0, valign=Gtk.Align.CENTER)
        options = box(True, 10)
        widget = card("Lighting")
        style = DynamicStyle(widget)
        dot_style = DynamicStyle(dots)

        def paint():
            _, uses_primary, uses_secondary = LIGHTING_EFFECTS[effect["kind"]]
            title.set_label(f"Onboard {LIGHTING_EFFECTS[effect['kind']][0]}" if known else "Onboard lighting" if profile.lighting_effects else "Brightness")
            rainbow = ["#FF3B30", "#34C759", "#0A84FF"] if effect["kind"] in ("spectrum", "wave", "pulse_random") else ["#8E8E93"]
            colors = [hex_color(effect["primary"])] if uses_primary else rainbow
            if uses_secondary:
                colors.append(hex_color(effect["secondary"]))
            if effect["kind"] == "static" and zone_colors:
                colors = [hex_color(color) for color in dict.fromkeys(zone_colors.values())]
            if not known:
                colors = ["#8E8E93"]
            if c.effect_running:
                title.set_label(f"Advanced {PRESETS[c.effect.preset].name}")
                colors = [hex_color(color) for color in c.effect.palette]
            strength = 0.10 + (c.state.brightness if c.state.brightness is not None else 255) / 255 * 0.22
            stops = [f"alpha({color}, {strength:.2f})" for color in colors] + (["alpha(white, 0.05)"] if len(colors) == 1 else [])
            style.set(f"& {{ background: linear-gradient(to bottom right, {', '.join(stops)}); }} & scale.snek > trough > highlight {{ background: {colors[0]}; }}")
            clear(dots)
            for i in range(len(colors)):
                dots.append(box(classes=[f"d{i}"], width_request=15, height_request=15))
            dot_style.set("".join(f"& > .d{i} {{ background: {color}; border-radius: 99px; border: 1px solid alpha(white, 0.62); }}" for i, color in enumerate(colors)))

        def change(**changes):
            nonlocal known
            known = True
            effect.update(changes)
            kind = effect["kind"]
            send = {"kind": kind}
            _, uses_primary, uses_secondary = LIGHTING_EFFECTS[kind]
            if uses_primary:
                send["primary"] = effect["primary"]
            if uses_secondary:
                send["secondary"] = effect["secondary"]
            if kind == "wave":
                send["wave_direction"] = effect["wave_direction"]
            if kind == "reactive":
                send["reactive_speed"] = effect["reactive_speed"]
            c.set_lighting(**send)
            zone_colors.clear()
            zone_colors.update(c.state.zone_colors)
            paint()
            if "kind" in changes:
                show_options()

        def change_zone(led, rgb):
            nonlocal known
            known = True
            c.set_lighting(zone=led, kind="static", primary=rgb)
            zone_colors.update(c.state.zone_colors)
            paint()

        def row(name, control):
            return box(False, 12, [label(name, "strong"), spacer(), control])

        def show_options():
            clear(options)
            kind = effect["kind"]
            _, uses_primary, uses_secondary = LIGHTING_EFFECTS[kind]
            if kind == "wave":
                options.append(row("Direction", segmented([(1, "Left"), (2, "Right")], effect["wave_direction"], lambda v: change(wave_direction=v))))
            if kind == "reactive":
                options.append(row("Speed", segmented([(i, str(i)) for i in range(1, 5)], effect["reactive_speed"], lambda v: change(reactive_speed=v))))
            if kind == "static" and len(zones) > 1:
                def split(apart):
                    self.zones_apart = apart
                    if not apart and len(set(zone_colors.values())) > 1:
                        change(primary=zone_colors[zones[0].led])
                    show_options()

                options.append(row("Zones", segmented([(False, "All Zones"), (True, "Individual Zones")], self.zones_apart, split)))
                if self.zones_apart:
                    for zone in zones:
                        options.append(row(zone.name, color_orb(zone_colors.get(zone.led, effect["primary"]), lambda rgb, led=zone.led: change_zone(led, rgb))))
                    return
            if uses_primary:
                options.append(row("Color" if kind == "static" else "Primary Color", color_orb(effect["primary"], lambda rgb: change(primary=rgb))))
            if uses_secondary:
                options.append(row("Secondary Color", color_orb(effect["secondary"], lambda rgb: change(secondary=rgb))))

        body, onboard = box(True, 10, [box(classes=["rule"])]), box(True, 10)
        onboard.append(box(False, 8, [icon("chip", 16, "#0A84FF"), wrapped("Onboard lighting is stored on the device and survives restart and reconnect.", "hint")]))
        if s.brightness is not None:
            percent = label(f"{round(s.brightness / 255 * 100)}%", "mono")

            def brightness(value):
                percent.set_label(f"{round(value)}%")
                c.set_value("brightness", round(value / 100 * 255))
                paint()

            body.append(box(True, 2, [box(False, 0, [label("Brightness", "strong"), spacer(), percent]), slider(100 * profile.min_brightness / 255, 100, s.brightness / 255 * 100, brightness)]))
        if profile.lighting_effects:
            presets = [(kind, LIGHTING_EFFECTS[kind][0]) for kind in profile.lighting_effects]
            if not known:
                onboard.append(wrapped("This device cannot report its lighting. Pick a preset to change it.", "hint"))
            if not known or effect["kind"] not in profile.lighting_effects:
                presets.insert(0, (None, LIGHTING_EFFECTS[effect["kind"]][0] if known else "Choose…"))
            chosen = effect["kind"] if known and effect["kind"] in profile.lighting_effects else None
            if len(presets) > 1:
                onboard.append(row("Preset", dropdown(presets, chosen, lambda kind: kind and change(kind=kind))))
            if chosen:
                show_options()
            onboard.append(options)
        if profile.frame_lights:
            advanced = self._advanced_lighting(row, paint)
            onboard.set_visible(not self.advanced)
            advanced.set_visible(self.advanced)

            def show_half(chosen):
                self.advanced = chosen
                onboard.set_visible(not chosen)
                advanced.set_visible(chosen)

            body.append(segmented([(False, "Onboard"), (True, "Advanced")], self.advanced, show_half))
            body.append(advanced)
        body.append(onboard)
        revealer = Gtk.Revealer(child=body, reveal_child=self.lighting_open)
        toggle_label = label("Collapse" if self.lighting_open else "Expand")
        toggle_icon = icon("up" if self.lighting_open else "down", 12)

        def toggle():
            self.lighting_open = not self.lighting_open
            revealer.set_reveal_child(self.lighting_open)
            toggle_label.set_label("Collapse" if self.lighting_open else "Expand")
            toggle_icon.set_from_paintable(icon_texture("up" if self.lighting_open else "down", 12))

        widget.append(box(False, 12, [title, spacer(), dots, button(box(False, 6, [toggle_icon, toggle_label]), toggle, "soft")]))
        widget.append(revealer)
        paint()
        return widget

    def _advanced_lighting(self, row, repaint):
        """Effects the app draws itself, frame by frame."""
        c, presets = self.controller, available_presets(self.controller.mouse.profile)
        options, status = box(True, 10), label("", "hint", hexpand=True, wrap=True)
        play = button("", lambda: (c.stop_effect if c.effect_running else c.start_effect)())
        on_connect = switch(c.effect_on_connect, c.set_effect_on_connect)

        def refresh():
            running = c.effect_running
            waiting = c.animator.is_waiting(c.device)
            status.set_label("Waiting for the device to wake up." if waiting else "Playing" if running else "Not playing")
            play.set_label("Stop" if running else "Play")
            play.set_css_classes(["soft"] if running else ["suggested-action"])
            on_connect.set_active(c.effect_on_connect)
            repaint()

        def change(**changes):
            c.set_effect(**changes)
            repaint()

        def set_color(index, rgb):
            palette = list(c.effect.palette)
            palette[index] = rgb
            change(palette=tuple(palette))

        def set_palette(palette):
            change(palette=tuple(palette))
            show_options()

        def percent_row(name, low, high, value, describe, on_change):
            shown = label(describe(value), "mono")

            def changed(new):
                shown.set_label(describe(new))
                on_change(new)

            return box(True, 2, [box(False, 0, [label(name, "strong"), spacer(), shown]), slider(low, high, value, changed)])

        def show_options():
            clear(options)
            effect = c.effect
            palette, preset = effect.palette, PRESETS[effect.preset]
            if effect.preset == "battery_meter":
                for i, name in enumerate(("Low", "Medium", "High")[:len(palette)]):
                    options.append(row(f"{name} battery color", color_orb(palette[i], lambda rgb, i=i: set_color(i, rgb))))
                options.append(percent_row("Low below", 1, 98, effect.low, lambda v: f"{round(v)}%", lambda v: change(low=round(v))))
                options.append(percent_row("Medium below", 2, 99, effect.medium, lambda v: f"{round(v)}%", lambda v: change(medium=round(v))))
                source = c.battery_source(c.device)
                if source != c.device:
                    options.append(wrapped(f"Shows the battery of {source.name}." if source else "Connect a wireless mouse by USB receiver to show its battery here.", "hint"))
                return
            options.append(percent_row("Speed", 0, 200, effect.speed * 100, lambda v: f"{round(v)}%", lambda v: change(speed=v / 100)))
            orbs = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, max_children_per_line=8, min_children_per_line=4, column_spacing=4, row_spacing=4, homogeneous=True, hexpand=True)
            for i, color in enumerate(palette):
                orb = color_orb(color, lambda rgb, i=i: set_color(i, rgb))
                orb.set_halign(Gtk.Align.CENTER)
                orbs.append(orb)
            tools = box(False, 6)
            if preset.max_colors > 1:
                fewer = button(icon("minus", 12, "#1c2420"), lambda: set_palette(c.effect.palette[:-1]), "round", tooltip="Remove the last color")
                more = button(icon("plus", 12, "#1c2420"), lambda: set_palette(c.effect.palette + c.effect.palette[-1:]), "round", tooltip="Add a color")
                fewer.set_sensitive(len(palette) > 1)
                more.set_sensitive(len(palette) < preset.max_colors)
                tools.append(fewer)
                tools.append(more)
            tools.append(button("Reset", lambda: set_palette(preset.palette), "soft", tooltip="Back to this effect's own colors"))
            options.append(box(False, 8, [label("Colors" if preset.max_colors > 1 else "Color", "strong"), spacer(), tools]))
            options.append(orbs)

        def pick(preset):
            change(preset=preset)
            show_options()

        show_options()
        self.refresh_effect = refresh
        refresh()
        return box(True, 10, [
            wrapped("OpenSnek plays these while it is running. They are not stored on the device, and use more battery on a wireless mouse.", "hint"),
            row("Effect", dropdown([(key, PRESETS[key].name) for key in presets], c.effect.preset, pick)), options,
            row("Play when the device connects", on_connect), box(False, 12, [status, play])])

    # -- buttons

    def _buttons_card(self):
        c = self.controller
        sections = {}
        bluetooth = c.mouse.profile.bluetooth  # not every mouse can report its buttons there, but all can change them
        for slot in c.mouse.profile.buttons:
            if slot.slot in c.state.raw_buttons or bluetooth:
                sections.setdefault(slot.group, []).append(self._binding_row(slot, c.state.buttons.get(slot.slot)))
        if not sections:
            return card("Buttons", wrapped("The mouse did not report its button assignments.", "hint"))
        for slot in c.mouse.profile.read_only_buttons:
            sections.setdefault(slot.group, []).append(box(False, 8, [mouse_icon(slot.icon, 24), label(slot.name), spacer(), label("Not editable", "secondary")], ["setting-row"], tooltip_text=slot.note))
        return card("Buttons", box(True, 16, [group(title, rows) for title, rows in sections.items()]))

    def _binding_row(self, slot, binding):
        content = box(False, 8, [mouse_icon(slot.icon, 24), label(slot.name), spacer()])
        if binding is None:
            content.append(label("Custom" if slot.slot in self.controller.state.raw_buttons else "Not reported", "secondary"))
        else:
            if binding.turbo:
                content.append(label(f"Turbo · {turbo_to_presses(binding.turbo_rate)}/s", "secondary"))
            name, _, icon_name, _ = KINDS[binding.kind]
            if binding.kind == "keyboard_simple":
                content.append(label(keys.describe(binding.hid_key, binding.modifiers), "key"))
            else:
                if binding.kind == "dpi_clutch":
                    content.append(label(f"{binding.clutch_dpi:,} DPI", "secondary"))
                if icon_name:
                    content.append(mouse_icon(icon_name, 18))
                content.append(label(name, *(["secondary"] if binding.kind == "default" else [])))
        return button(content, lambda: BindingDialog(slot, binding, self.controller.mouse.profile, lambda new: self.controller.set_button(slot.slot, new)).present(self), "binding-row", tooltip=f"Change {slot.name}")

    # -- profiles stored on the mouse

    def _onboard_menu(self):
        c, s = self.controller, self.controller.state

        def dot(number):
            widget = box(classes=["dot"], valign=Gtk.Align.CENTER)
            DynamicStyle(widget).set(f"& {{ background: {ONBOARD_COLORS[(number - 1) % 5]}; }}")
            return widget

        popover = Gtk.Popover()
        face = box(False, 7, [dot(s.onboard_active), label(s.onboard_names.get(s.onboard_active, f"Profile {s.onboard_active}"), ellipsize=3, max_width_chars=18)])
        menu = Gtk.MenuButton(child=face, popover=popover, css_classes=["soft", "profile"], valign=Gtk.Align.CENTER, tooltip_text="Switch between the profiles stored on the mouse")

        def do(action, *values):
            popover.popdown()
            action(*values)

        def create(entry):
            name = self._valid_name(entry.get_text())
            if name:
                do(c.create_onboard, name)

        rows = [label("On the mouse", "card-title")]
        for number, name in s.onboard_names.items():
            content = box(False, 8, [dot(number), label(name, hexpand=True, ellipsize=3)] + ([icon("check")] if number == s.onboard_active else []))
            choice = button(content, lambda n=number: do(c.activate_onboard, n), "soft")
            choice.set_hexpand(True)
            line = box(False, 4, [choice, button(icon("pencil"), lambda n=number: do(self._rename_onboard, n), "flat", tooltip=f"Rename {name}")])
            erase = button(icon("trash"), lambda n=number: do(self._delete_onboard, n), "flat", tooltip="The first profile cannot be deleted" if number == BASE else f"Delete {name}")
            erase.set_sensitive(number != BASE)
            line.append(erase)
            rows.append(line)
        if len(s.onboard_names) < c.mouse.profile.onboard_profiles:
            entry = Gtk.Entry(placeholder_text="New profile name", hexpand=True, max_length=NAME_LENGTH)
            entry.connect("activate", create)
            rows.append(box(False, 8, [entry, button("Create", lambda: create(entry), "suggested-action")]))
            rows.append(wrapped("A new profile starts as a copy of the one in use.", "hint"))
        rows.append(wrapped("Changes go to the profile in use. The others stay as they are.", "hint"))
        popover.set_child(box(True, 8, rows, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8, width_request=320))
        return menu

    def _valid_name(self, text):
        try:
            return checked_name(text)
        except ValueError as error:
            self._say(str(error))
            return None

    def _rename_onboard(self, number):
        entry = Gtk.Entry(text=self.controller.state.onboard_names[number], max_length=NAME_LENGTH, activates_default=True)
        dialog = Adw.AlertDialog(heading="Rename profile", extra_child=entry, default_response="rename", close_response="cancel")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("rename", "Rename")
        dialog.set_response_appearance("rename", Adw.ResponseAppearance.SUGGESTED)
        device = self.controller.device

        def answered(_dialog, response):
            name = self._valid_name(entry.get_text()) if response == "rename" else None
            if name and self._still_shown(device):
                self.controller.rename_onboard(number, name)

        dialog.connect("response", answered)
        dialog.present(self)

    def _delete_onboard(self, number):
        name = self.controller.state.onboard_names[number]
        dialog = Adw.AlertDialog(heading="Delete this profile?", default_response="cancel", close_response="cancel",
                                 body=f"“{name}” and its settings will be erased from the mouse. This cannot be undone.")
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("delete", "Delete")
        dialog.set_response_appearance("delete", Adw.ResponseAppearance.DESTRUCTIVE)
        device = self.controller.device

        def answered(_dialog, response):
            if response == "delete" and self._still_shown(device, number, name):
                self.controller.delete_onboard(number)

        dialog.connect("response", answered)
        dialog.present(self)

    def _still_shown(self, device, number=None, name=None):
        """False when the mouse was swapped, or its profiles changed, while a dialog was open."""
        c = self.controller
        same = c.status == "ready" and c.device == device and (number is None or c.state.onboard_names.get(number) == name)
        if not same:
            self._say("The mouse changed in the meantime, so nothing was done.")
        return same

    # -- profiles saved on this computer

    def _profile_menu(self):
        c = self.controller
        menu = Gtk.MenuButton(label="Profiles", css_classes=["soft", "profile"], valign=Gtk.Align.CENTER, tooltip_text="Save and load profiles")
        popover = Gtk.Popover()
        menu.set_popover(popover)

        def fill(*_):
            rows = [label("Profiles", "card-title")]
            for name in sorted(c.saved_profiles, key=str.lower):
                rows.append(box(False, 8, [label(name, hexpand=True, ellipsize=3), button("Load", lambda n=name: load(n), "soft"),
                                           button(icon("trash"), lambda n=name: delete(n), "flat", tooltip=f"Delete {name}")]))
            if not c.saved_profiles:
                rows.append(label("No saved profiles yet", "hint"))
            entry = Gtk.Entry(placeholder_text="Profile name", hexpand=True, max_length=40)
            entry.connect("activate", lambda e: save(e))
            rows.append(box(False, 8, [entry, button("Save current", lambda: save(entry), "suggested-action")]))
            rows.append(wrapped("Saved on this computer. Loading one writes it to the device.", "hint"))
            popover.set_child(box(True, 10, rows, margin_top=8, margin_bottom=8, margin_start=8, margin_end=8, width_request=320))

        def save(entry):
            name = entry.get_text().strip()
            if name:
                c.save_profile(name)
                fill()

        def load(name):
            popover.popdown()
            c.apply_snapshot(c.saved_profiles[name])

        def delete(name):
            c.delete_profile(name)
            fill()

        popover.connect("show", fill)
        return menu

    # -- settings page

    def _build_settings(self):
        d = self.desktop
        rows = [box(False, 8, [label("Start at login"), spacer(), switch(d.start_at_login, d.set_start_at_login)], ["setting-row"])]
        if d.has_tray:
            rows.append(box(False, 8, [label("Keep running in the tray when the window closes"), spacer(), switch(d.keep_running, d.set_keep_running)], ["setting-row"]))
        self.detail.append(label("Settings", "device-title"))
        popup = box(False, 8, [label("Show the new DPI when you press the DPI button", wrap=True), spacer(), switch(d.dpi_popup, d.set_dpi_popup)], ["setting-row"])
        self.detail.append(card("General", group("Startup", rows), group("Pop-up", [popup])))
        if RELEASES_URL:
            self.detail.append(card("Updates", wrapped("New versions are published on GitHub. OpenSnek does not go online, so it cannot tell you when there is one.", "hint"),
                                    box(False, 0, [Gtk.LinkButton(uri=RELEASES_URL, label="Open the download page")])))
        self.detail.append(card("About", label(f"OpenSnek for Linux {__version__}", "strong"),
                                wrapped(f"An unofficial Linux port of OpenSnek by gh123man and contributors, based on commit {UPSTREAM_COMMIT[:7]}. Apache License 2.0. Not affiliated with Razer.", "hint"),
                                box(False, 0, [Gtk.LinkButton(uri="https://github.com/gh123man/OpenSnek", label="Original project")])))
