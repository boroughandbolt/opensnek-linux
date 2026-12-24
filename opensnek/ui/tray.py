"""Tray icon using the StatusNotifierItem D-Bus interface that KDE Plasma and others support."""

import os

from gi.repository import GdkPixbuf, Gio, GLib

from .widgets import RESOURCES

WATCHER = "org.kde.StatusNotifierWatcher"
XML = """<node><interface name="org.kde.StatusNotifierItem">
<property name="Category" type="s" access="read"/><property name="Id" type="s" access="read"/>
<property name="Title" type="s" access="read"/><property name="Status" type="s" access="read"/>
<property name="IconName" type="s" access="read"/><property name="IconPixmap" type="a(iiay)" access="read"/>
<property name="ToolTip" type="(sa(iiay)ss)" access="read"/><property name="ItemIsMenu" type="b" access="read"/>
<method name="Activate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="SecondaryActivate"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="ContextMenu"><arg type="i" direction="in"/><arg type="i" direction="in"/></method>
<method name="Scroll"><arg type="i" direction="in"/><arg type="s" direction="in"/></method>
<signal name="NewToolTip"/></interface></node>"""


def _pixmap(size=64):
    pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_size(str(RESOURCES / "opensnek.png"), size, size).add_alpha(False, 0, 0, 0)
    width, height, stride, rgba = pixbuf.get_width(), pixbuf.get_height(), pixbuf.get_rowstride(), pixbuf.get_pixels()
    argb = bytearray()
    for y in range(height):
        for x in range(width):
            i = y * stride + x * 4
            argb += bytes((rgba[i + 3], rgba[i], rgba[i + 1], rgba[i + 2]))
    return GLib.Variant("a(iiay)", [(width, height, bytes(argb))])


class Tray:
    def __init__(self, on_activate, on_available):
        self.on_activate, self.on_available = on_activate, on_available
        self.tooltip = "OpenSnek"
        self.available = False
        self.pixmap = _pixmap()
        self.name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self.bus = Gio.bus_get_sync(Gio.BusType.SESSION)
        self.bus.register_object("/StatusNotifierItem", Gio.DBusNodeInfo.new_for_xml(XML).interfaces[0], self._call, self._get, None)
        Gio.bus_own_name_on_connection(self.bus, self.name, Gio.BusNameOwnerFlags.NONE, None, None)
        Gio.bus_watch_name_on_connection(self.bus, WATCHER, Gio.BusNameWatcherFlags.NONE, self._appeared, lambda *_: self._set_available(False))

    def _appeared(self, *_):
        def registered(bus, result):
            try:
                bus.call_finish(result)
                self._set_available(True)
            except GLib.Error:
                self._set_available(False)

        self.bus.call(WATCHER, "/StatusNotifierWatcher", WATCHER, "RegisterStatusNotifierItem", GLib.Variant("(s)", (self.name,)), None, Gio.DBusCallFlags.NONE, 3000, None, registered)

    def _set_available(self, value):
        self.available = value
        self.on_available(value)

    def set_tooltip(self, text):
        if text != self.tooltip:
            self.tooltip = text
            self.bus.emit_signal(None, "/StatusNotifierItem", "org.kde.StatusNotifierItem", "NewToolTip", None)

    def _call(self, _bus, _sender, _path, _interface, method, _args, invocation):
        invocation.return_value(None)
        if method in ("Activate", "ContextMenu"):
            self.on_activate()

    def _get(self, _bus, _sender, _path, _interface, name):
        return {"Category": GLib.Variant("s", "Hardware"), "Id": GLib.Variant("s", "opensnek"), "Title": GLib.Variant("s", "OpenSnek"),
                "Status": GLib.Variant("s", "Active"), "IconName": GLib.Variant("s", ""), "IconPixmap": self.pixmap,
                "ToolTip": GLib.Variant("(sa(iiay)ss)", ("", [], "OpenSnek", self.tooltip)), "ItemIsMenu": GLib.Variant("b", False)}[name]
