"""The small panel opened from the tray icon, matching OpenSnek's menu bar panel."""

from gi.repository import Gtk

from ..profiles import threshold_percent
from .widgets import battery, box, button, clear, dpi_slider, icon, label, spacer, switch, wrapped

STATUS = {"none": "No device", "permission": "Permission needed", "loading": "Connecting", "asleep": "Waiting for device", "unsupported": "Unsupported", "ready": "Connected"}


class QuickPanel(Gtk.Window):
    def __init__(self, app, controller, desktop, show_main, show_settings, quit_app):
        super().__init__(application=app, title="OpenSnek quick controls", resizable=False, hide_on_close=True, css_classes=["quick-panel"], default_width=320)
        self.controller, self.desktop = controller, desktop
        self.actions = (show_main, show_settings, quit_app)
        self.body = box(True, 12, margin_top=14, margin_bottom=14, margin_start=14, margin_end=14)
        self.set_child(self.body)
        controller.listen(lambda event, _: self.get_visible() and event in ("state", "dpi", "battery") and self.rebuild())

    def toggle(self):
        if self.get_visible():
            self.set_visible(False)
        else:
            self.rebuild()
            self.present()

    def rebuild(self):
        clear(self.body)
        c, s = self.controller, self.controller.state
        ready = c.status == "ready" and s is not None
        self.body.append(box(True, 4, [label("Device", "group-title"), label(c.device.name if c.device else "No supported device found", "strong", wrap=True)]))
        status = box(False, 7, [box(classes=["dot"] if ready else ["dot", "warn" if c.device else "off"], valign=Gtk.Align.CENTER), label(STATUS[c.status], "strong"), spacer()])
        if ready and s.battery is not None:
            low = not s.charging and s.low_battery_raw is not None and s.battery <= threshold_percent(s.low_battery_raw)
            status.append(battery(s.battery, s.charging, low, small=True))
        self.body.append(status)
        if ready and s.stages:
            stages = s.stages
            if len(stages.values) > 1:
                picks = box(False, 6, homogeneous=True)
                for i, dpi in enumerate(stages.values):
                    picks.append(button(str(dpi), lambda i=i: c.select_stage(i), "quick-stage", *(["active"] if i == stages.active else [])))
                self.body.append(picks)
            value = label(str(stages.values[stages.active]), "mono")

            def drag(dpi):
                value.set_label(str(dpi))
                c.set_stage_value(stages.active, dpi)

            title = f"Stage {stages.active + 1} DPI" if len(stages.values) > 1 else "DPI"
            self.body.append(box(True, 2, [box(False, 0, [label(title, "strong"), spacer(), value]), dpi_slider(c.mouse.profile.max_dpi, stages.values[stages.active], drag)]))
        elif c.status == "permission":
            self.body.append(wrapped("Open OpenSnek to finish the one-time setup.", "hint"))
        self.body.append(box(classes=["rule"]))
        show_main, show_settings, quit_app = self.actions

        def action(icon_name, text, callback):
            def run():
                self.set_visible(False)
                callback()
            widget = button(box(False, 10, [icon(icon_name), label(text)]), run, "action")
            widget.set_hexpand(True)
            return widget

        self.body.append(action("windows", "Show OpenSnek", show_main))
        self.body.append(action("gear", "Settings…", show_settings))
        self.body.append(box(False, 10, [icon("check"), label("Start at login"), spacer(), switch(self.desktop.start_at_login, self.desktop.set_start_at_login)], ["toggle-row"]))
        self.body.append(action("power", "Quit", quit_app))
