"""Runs the real Bluetooth connection code against a stand-in for BlueZ on a private message bus."""

import os
import shutil
import socket
import threading
import unittest

from gi.repository import Gio, GLib

from opensnek import bluez
from opensnek.bluetooth import BluetoothMouse
from opensnek.device import Stages
from opensnek.profiles import BLUETOOTH_PROFILES
from opensnek.simulator import SimulatedBluetooth
from opensnek.transport import DeviceGone, MouseAsleep, OpenSnekError

MOUSE = "/org/bluez/hci0/dev_AA"
SERVICE, WRITE, NOTIFY = MOUSE + "/service1", MOUSE + "/service1/char1", MOUSE + "/service1/char2"
XML = """<node><interface name="org.freedesktop.DBus.ObjectManager"><method name="GetManagedObjects"><arg direction="out" type="a{oa{sa{sv}}}"/></method></interface>
<interface name="org.bluez.GattCharacteristic1"><method name="WriteValue"><arg direction="in" type="ay"/><arg direction="in" type="a{sv}"/></method>
<method name="AcquireNotify"><arg direction="in" type="a{sv}"/><arg direction="out" type="h"/><arg direction="out" type="q"/></method></interface></node>"""


class FakeBlueZ:
    def __init__(self, address, profile):
        self.sim, self.frames, self.end, self.silent, self.kinds = SimulatedBluetooth(profile), [], None, False, set()
        self.context, ready = GLib.MainContext.new(), threading.Event()

        def serve():
            self.context.push_thread_default()
            flags = Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
            self.bus = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
            manager, channel = Gio.DBusNodeInfo.new_for_xml(XML).interfaces
            self.bus.register_object("/", manager, self.call, None, None)
            for path in (WRITE, NOTIFY):
                self.bus.register_object(path, channel, self.call, None, None)
            self.bus.call_sync("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus", "RequestName", GLib.Variant("(su)", ("org.bluez", 0)), None, 0, -1, None)
            self.loop = GLib.MainLoop.new(self.context, False)
            ready.set()
            self.loop.run()

        threading.Thread(target=serve, daemon=True).start()
        ready.wait(5)

    def call(self, _bus, _sender, path, _interface, method, arguments, invocation):
        if method == "GetManagedObjects":
            s, product = GLib.Variant, self.sim.profile.product_id
            objects = {MOUSE: {"org.bluez.Device1": {"Modalias": s("s", f"bluetooth:v068Ep{product:04X}d0001"), "Connected": s("b", True)}},
                       SERVICE: {"org.bluez.GattService1": {"UUID": s("s", bluez.SERVICE)}},
                       WRITE: {"org.bluez.GattCharacteristic1": {"UUID": s("s", bluez.WRITE), "Service": s("o", SERVICE)}},
                       NOTIFY: {"org.bluez.GattCharacteristic1": {"UUID": s("s", bluez.NOTIFY), "Service": s("o", SERVICE)}}}
            invocation.return_value(GLib.Variant("(a{oa{sa{sv}}})", (objects,)))
        elif method == "AcquireNotify":
            if self.end:
                invocation.return_dbus_error("org.bluez.Error.NotPermitted", "Notify acquired")
                return
            self.end, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.end.send(bytes.fromhex("0100000000000003"))  # some mice greet each new connection
            files = Gio.UnixFDList.new_from_array([theirs.detach()])
            invocation.return_value_with_unix_fd_list(GLib.Variant("(hq)", (0, 23)), files)
        else:
            frame, options = arguments.unpack()
            self.kinds.add((path, options["type"]))
            invocation.return_value(None)
            self.frames.append(bytes(frame))
            if sum(map(len, self.frames[1:])) >= self.frames[0][1]:
                writes, self.frames = self.frames, []
                for reply in [] if self.silent else self.sim.exchange(writes, lambda frames: True):
                    self.end.send(reply)

    def disconnect(self):
        self.end.close()
        self.end = None


@unittest.skipUnless(shutil.which("dbus-daemon"), "needs dbus-daemon")
class BlueZTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daemon = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        cls.daemon.up()
        os.environ["DBUS_SYSTEM_BUS_ADDRESS"] = cls.daemon.get_bus_address()
        cls.blue = FakeBlueZ(cls.daemon.get_bus_address(), BLUETOOTH_PROFILES[0x00AC])

    @classmethod
    def tearDownClass(cls):
        cls.blue.loop.quit()
        os.environ.pop("DBUS_SYSTEM_BUS_ADDRESS")
        cls.daemon.stop()

    def setUp(self):
        self.device, = bluez.discover()
        self.link = bluez.BluetoothLink(self.device)
        self.mouse = BluetoothMouse(self.device.profile, self.link)

    def tearDown(self):
        self.link.close()
        if self.blue.end:
            self.blue.disconnect()
        self.blue.silent = False

    def test_read_and_write(self):
        state = self.mouse.read_state()
        self.assertEqual((state.stages.values, state.battery, state.onboard_names[2]), ((800, 1600, 3200), 86, "Game 2"))
        self.mouse.set_stages(Stages(1, (500, 600), (1, 2, 3)))
        self.assertEqual(self.mouse.read_state(include_buttons=False).stages.values, (500, 600))
        self.assertEqual(self.blue.kinds, {(WRITE, "request")})

    def test_silent_mouse(self):
        self.mouse.get_battery()
        self.blue.silent = True
        with self.assertRaises(MouseAsleep):
            self.mouse.set_sleep_timeout(300)

    def test_disconnect_and_return(self):
        self.mouse.get_battery()
        self.blue.disconnect()
        with self.assertRaises(DeviceGone):
            self.mouse.get_battery()
        self.assertEqual(self.mouse.get_battery()[0], 86)

    def test_second_program_is_kept_out(self):
        self.mouse.get_battery()
        with self.assertRaisesRegex(OpenSnekError, "Another program"):
            BluetoothMouse(self.device.profile, bluez.BluetoothLink(self.device)).get_battery()

    def test_watcher(self):
        loop = GLib.MainLoop()
        watcher = bluez.Watcher(loop.quit)
        watcher.refresh()
        GLib.timeout_add_seconds(5, loop.quit)
        loop.run()
        self.assertEqual(watcher.devices, [self.device])


if __name__ == "__main__":
    unittest.main()
