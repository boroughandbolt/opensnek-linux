"""Application start-up and the pieces that belong to the desktop rather than the mouse."""

import logging
import os
import sys
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from .. import bluez  # noqa: E402
from ..bluetooth import BluetoothMouse  # noqa: E402
from ..controller import Controller  # noqa: E402
from ..device import Mouse  # noqa: E402
from ..simulator import DEMO_DEVICES, open_demo  # noqa: E402
from ..store import Store  # noqa: E402
from ..transport import HidrawTransport, discover, is_profile_switch, parse_dpi_event  # noqa: E402

log = logging.getLogger("opensnek")
PROJECT = Path(__file__).resolve().parent.parent.parent


class Desktop:
    """Start at login and tray behaviour."""

    def __init__(self, store):
        self.store = store
        self.has_tray = False
        self.autostart = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "autostart" / "io.github.opensnek.Linux.desktop"

    @property
    def start_at_login(self):
        return self.autostart.exists()

    def set_start_at_login(self, on):
        if on:
            self.autostart.parent.mkdir(parents=True, exist_ok=True)
            launcher = "".join("\\" + c if c in '\\"`$' else c for c in str(PROJECT / "opensnek.sh")).replace("%", "%%")
            launcher = launcher.replace("\\", "\\\\")  # desktop files unescape values once before Exec quoting applies
            self.autostart.write_text(f'[Desktop Entry]\nType=Application\nName=OpenSnek\nExec="{launcher}" --background\nTerminal=false\n')
        else:
            self.autostart.unlink(missing_ok=True)

    @property
    def keep_running(self):
        return self.store.data.get("keep_running", True)

    def set_keep_running(self, on):
        self.store.data["keep_running"] = on
        self.store.save()

    @property
    def dpi_popup(self):
        return self.store.data.get("dpi_popup", True)

    def set_dpi_popup(self, on):
        self.store.data["dpi_popup"] = on
        self.store.save()


def cancel_timer(timer):
    if GLib.MainContext.default().find_source_by_id(timer):
        GLib.source_remove(timer)


def open_mouse(device):
    if device.connection == "USB":
        return Mouse(device.profile, HidrawTransport(device.control_path))
    return BluetoothMouse(device.profile, bluez.BluetoothLink(device))


class App(Adw.Application):
    def __init__(self, demo=False, background=False, store=None):
        flags = Gio.ApplicationFlags.NON_UNIQUE if demo else Gio.ApplicationFlags.DEFAULT_FLAGS
        super().__init__(application_id="io.github.opensnek.Linux", flags=flags)
        self.demo, self.background = demo, background
        self.store = store
        self.window = self.quick = self.tray = self.popup = None
        self.event_sources, self.event_device = [], None

    def do_startup(self):
        Adw.Application.do_startup(self)
        Adw.StyleManager.get_default().set_color_scheme(Adw.ColorScheme.FORCE_DARK)
        css = Gtk.CssProvider()
        css.load_from_path(str(Path(__file__).with_name("style.css")))
        Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        if self.store is None:
            self.store = Store(os.path.join(GLib.get_user_runtime_dir(), "opensnek-demo") if self.demo else None)
        self.desktop = Desktop(self.store)
        self.bluetooth = bluez.Watcher(lambda: self.controller.poll())
        self.controller = Controller(
            self.store, (lambda: DEMO_DEVICES) if self.demo else self._discover, open_demo if self.demo else open_mouse,
            lambda function, *args: GLib.idle_add(lambda: function(*args) and False),
            lambda ms, callback: GLib.timeout_add(ms, lambda: callback() and False), cancel_timer)
        if self.get_dbus_connection():
            self.popup = Popup(self.get_dbus_connection())
        self.controller.listen(self._changed)
        self.controller.poll()
        GLib.timeout_add_seconds(2, lambda: self.controller.poll() or True)
        GLib.timeout_add_seconds(2, lambda: self._follow_dpi() or True)
        GLib.timeout_add_seconds(60, lambda: self.controller.refresh_battery() or True)
        self._pause_when_locked()
        if not self.demo:
            try:
                self.tray = Tray(self.show_quick, self._tray_available)
            except GLib.Error as error:
                log.info("no tray: %s", error.message)

    def _discover(self):
        self.bluetooth.refresh()
        return discover() + self.bluetooth.devices

    def _follow_dpi(self):
        """Ask for the DPI while it is on screen, unless the mouse announces changes itself."""
        visible = any(w is not None and w.get_visible() for w in (self.window, self.quick))
        announced = self.event_sources and self.event_device.connection == "USB"  # over Bluetooth not known for every model
        if visible and not announced and not self.demo:
            self.controller.refresh_live()

    def _pause_when_locked(self):
        """Animated lighting rests while the screen is locked. KDE and GNOME announce that differently."""
        bus = self.get_dbus_connection()
        for interface in ("org.freedesktop.ScreenSaver", "org.gnome.ScreenSaver") if bus else ():
            bus.signal_subscribe(interface, interface, "ActiveChanged", None, None, Gio.DBusSignalFlags.NONE,
                                 lambda _bus, _sender, _path, _interface, _signal, values: self.controller.animator.pause(values.unpack() == (True,)))

    def _tray_available(self, available):
        self.desktop.has_tray = available
        if self.background and available and not self.window:
            self.hold()
        elif self.background and not available and not self.window:
            self.show_main()  # without a tray there would be no way to reach the app
        self.background = False

    def do_activate(self):
        if self.background and self.tray:
            self.hold()
            GLib.timeout_add_seconds(5, lambda: self.release() and False)  # until the tray answers
        else:
            self.show_main()

    def show_main(self):
        if self.window is None:
            self.window = MainWindow(self, self.controller, self.desktop, PROJECT / "packaging" / "70-opensnek.rules")
            self.window.connect("close-request", self._closing)
        self.window.present()

    def show_settings(self):
        self.show_main()
        self.window.show_settings()

    def show_quick(self):
        if self.quick is None:
            self.quick = QuickPanel(self, self.controller, self.desktop, self.show_main, self.show_settings, self.quit)
        self.quick.toggle()

    def _closing(self, window):
        if self.desktop.has_tray and self.desktop.keep_running:
            window.set_visible(False)
            return True
        self.quit()
        return True

    def _changed(self, event, _detail):
        c = self.controller
        if self.tray and event in ("state", "dpi", "battery"):
            if c.status == "ready":
                battery = f" · {c.state.battery}%" if c.state.battery is not None else ""
                dpi = f": {c.state.dpi} DPI" if c.state.dpi else ""
                self.tray.set_tooltip(f"{c.device.name}{dpi}{battery}")
            else:
                self.tray.set_tooltip("OpenSnek")
        if event == "dpi_button" and self.popup and self.desktop.dpi_popup:
            self.popup.show(describe(c.state.stages))
        if event == "state":
            self._watch_dpi_button()

    def _watch_dpi_button(self):
        """Follow the DPI button on the mouse. Reads only this mouse's own event nodes."""
        c = self.controller
        wanted = c.device if c.status == "ready" else None
        if wanted == self.event_device:
            return
        for source, fd in self.event_sources:
            cancel_timer(source)
            os.close(fd)
        self.event_sources, self.event_device = [], wanted
        for path in wanted.event_paths if wanted else ():
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
            except OSError as error:
                log.info("cannot follow the DPI button on %s: %s", path, error.strerror)
                continue
            self.event_sources.append((GLib.unix_fd_add_full(GLib.PRIORITY_DEFAULT, fd, GLib.IOCondition.IN | GLib.IOCondition.HUP | GLib.IOCondition.ERR, self._dpi_report), fd))

    def _dpi_report(self, fd, _condition):
        try:
            report = os.read(fd, 64)
        except BlockingIOError:
            return True
        except OSError:
            return False  # unplugged; poll() notices and closes the file
        reading = parse_dpi_event(report, self.controller.mouse.profile.max_dpi) if self.controller.mouse else None
        if reading:
            self.controller.dpi_event(reading)
        elif is_profile_switch(report):
            self.controller.onboard_event()
        return True

    def do_shutdown(self):
        self.controller.shutdown()
        Adw.Application.do_shutdown(self)


from .popup import Popup, describe  # noqa: E402
from .quick import QuickPanel  # noqa: E402
from .tray import Tray  # noqa: E402
from .window import MainWindow  # noqa: E402


def main(demo=False, background=False):
    return App(demo, background).run([sys.argv[0]])
