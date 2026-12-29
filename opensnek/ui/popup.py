"""Shows a new DPI on the screen for a moment, like a change of volume."""

from gi.repository import Gio, GLib

ICON = "input-mouse"


def describe(stages):
    x, y = stages.pairs[stages.active]
    return f"{x:,} DPI · Stage {stages.active + 1}" if x == y else f"{x:,} × {y:,} DPI · Stage {stages.active + 1}"


class Popup:
    def __init__(self, bus):
        self.bus, self._notification = bus, 0

    def show(self, text):
        """KDE's own pop-up. Other desktops have none for programs to use and get a notification."""
        self.bus.call("org.kde.plasmashell", "/org/kde/osdService", "org.kde.osdService", "showText", GLib.Variant("(ss)", (ICON, text)),
                      None, Gio.DBusCallFlags.NO_AUTO_START, 1000, None, lambda bus, result: self._answered(bus, result, text))

    def _answered(self, bus, result, text):
        try:
            bus.call_finish(result)
        except GLib.Error:
            self._notify(text)

    def _notify(self, text):
        hints = {"transient": GLib.Variant("b", True), "urgency": GLib.Variant("y", 0)}  # not kept in the list of notifications
        arguments = GLib.Variant("(susssasa{sv}i)", ("OpenSnek", self._notification, ICON, text, "", [], hints, 1500))
        self.bus.call("org.freedesktop.Notifications", "/org/freedesktop/Notifications", "org.freedesktop.Notifications", "Notify", arguments,
                      GLib.VariantType("(u)"), Gio.DBusCallFlags.NONE, 1000, None, self._notified)

    def _notified(self, bus, result):
        try:
            self._notification = bus.call_finish(result).unpack()[0]  # the next one replaces it
        except GLib.Error:
            pass  # no notifications on this desktop
