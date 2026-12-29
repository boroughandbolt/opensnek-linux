"""Finds Bluetooth mice through BlueZ, the Linux Bluetooth service, and exchanges messages with them.

Settings go through the service that Razer mice announce for them; mouse movement, clicks and keys never pass through it.
`event_paths` is the mouse's ordinary input, where it also announces a new DPI. Everything else read there is dropped."""

import os
import re
import select
import time
from dataclasses import dataclass, field
from pathlib import Path

from gi.repository import Gio, GLib

from .profiles import BLUETOOTH_PROFILES, BLUETOOTH_VENDOR_IDS
from .transport import DeviceGone, MouseAsleep, OpenSnekError, PermissionNeeded

SERVICE = "52401523-f97c-7f90-0e7f-6c6f4e36db1c"
WRITE = "52401524-f97c-7f90-0e7f-6c6f4e36db1c"
NOTIFY = "52401525-f97c-7f90-0e7f-6c6f4e36db1c"
MANAGER = ("org.bluez", "/", "org.freedesktop.DBus.ObjectManager", "GetManagedObjects", None, GLib.VariantType("(a{oa{sa{sv}}})"), Gio.DBusCallFlags.NO_AUTO_START)


@dataclass(frozen=True)
class FoundBluetoothDevice:
    product_id: int
    name: str
    path: str                 # BlueZ object of the mouse
    write_path: str = field(repr=False)
    notify_path: str = field(repr=False)
    address: str = field(repr=False, default="")
    connection = "Bluetooth"

    @property
    def event_paths(self):
        return input_nodes(self.address)

    @property
    def profile(self):
        return BLUETOOTH_PROFILES.get(self.product_id)


def input_nodes(address, sysfs="/sys/class/hidraw", dev="/dev"):
    """The input node of the connected mouse with this address, if it can announce DPI changes."""
    found = []
    for node in sorted(Path(sysfs).glob("hidraw*")) if address else ():
        try:
            uevent = dict(line.split("=", 1) for line in (node / "device/uevent").read_text().splitlines() if "=" in line)
            if uevent.get("HID_ID", "").startswith("0005:") and uevent.get("HID_UNIQ", "").lower() == address.lower() \
                    and b"\x85\x05" in (node / "device/report_descriptor").read_bytes():
                found.append(f"{dev}/{node.name}")
        except OSError:  # just disconnected
            continue
    return tuple(found)


def find_devices(objects):
    """Connected Razer mice in BlueZ's object tree {path: {interface: {property: value}}}."""
    found = []
    for path, interfaces in sorted(objects.items()):
        device = interfaces.get("org.bluez.Device1", {})
        ids = re.search(r":v([0-9A-F]{4})p([0-9A-F]{4})", device.get("Modalias", ""), re.I)
        if not (ids and device.get("Connected") and int(ids[1], 16) in BLUETOOTH_VENDOR_IDS):
            continue
        services = {p for p, i in objects.items() if p.startswith(path + "/") and i.get("org.bluez.GattService1", {}).get("UUID", "").lower() == SERVICE}
        channels = {}
        for channel_path, i in objects.items():
            channel = i.get("org.bluez.GattCharacteristic1", {})
            if channel.get("Service") in services:
                channels[channel["UUID"].lower()] = channel_path
        if WRITE in channels and NOTIFY in channels:
            product = int(ids[2], 16)
            profile = BLUETOOTH_PROFILES.get(product)
            found.append(FoundBluetoothDevice(product, profile.name if profile else f"Razer device {product:04X}", path, channels[WRITE], channels[NOTIFY], device.get("Address", "")))
    return found


def discover():
    """Asks BlueZ and waits for the answer. An empty list when there is no Bluetooth."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        return find_devices(bus.call_sync(*MANAGER, 3000, None).unpack()[0])
    except GLib.Error:
        return []


class Watcher:
    """Keeps `devices` current without ever making the window wait for the Bluetooth service."""

    def __init__(self, changed):
        self.devices, self._changed, self._asking, self._bus = [], changed, False, None

    def refresh(self):
        if self._asking:
            return
        self._asking = True
        if self._bus:
            self._bus.call(*MANAGER, 5000, None, self._answered)
        else:
            Gio.bus_get(Gio.BusType.SYSTEM, None, self._connected)

    def _connected(self, _source, result):
        self._asking = False
        try:
            self._bus = Gio.bus_get_finish(result)
        except GLib.Error:
            return
        self.refresh()

    def _answered(self, bus, result):
        self._asking = False
        try:
            devices = find_devices(bus.call_finish(result).unpack()[0])
        except GLib.Error:  # no Bluetooth service
            devices = []
        if devices != self.devices:
            self.devices = devices
            self._changed()


def _translate(error):
    name = Gio.DBusError.get_remote_error(error) or ""
    if name.endswith(("AccessDenied", "NotAuthorized")):
        return PermissionNeeded("This computer does not let your user account use Bluetooth devices.")
    if name.endswith(("UnknownObject", "UnknownMethod", "NotConnected", "ServiceUnknown", "NameHasNoOwner")):
        return DeviceGone("The mouse disconnected from Bluetooth.")
    if name.endswith("NotPermitted"):
        return OpenSnekError("Another program is using this mouse's Bluetooth settings. Close it and try again.")
    return MouseAsleep("The mouse did not answer over Bluetooth. Move it to wake it up.")


class BluetoothLink:
    """One request at a time. BlueZ gives the reply channel to a single program, so two cannot interleave."""

    SILENCE = 0.12  # a reply is over when nothing follows for this long, as in OpenSnek

    def __init__(self, device):
        self.device, self._fd = device, None

    def _call(self, path, method, arguments):
        bus = Gio.bus_get_sync(Gio.BusType.SYSTEM)
        try:
            return bus.call_with_unix_fd_list_sync("org.bluez", path, "org.bluez.GattCharacteristic1", method, arguments, None, Gio.DBusCallFlags.NO_AUTO_START, 5000, None, None)
        except GLib.Error as error:
            raise _translate(error) from error

    def _open(self):
        if self._fd is None:
            answer, files = self._call(self.device.notify_path, "AcquireNotify", GLib.Variant("(a{sv})", ({},)))
            self._fd = files.get(answer.unpack()[0])
        return self._fd

    def close(self):
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None

    def _receive(self, timeout):
        """One notification, or None when the time is up."""
        poll = select.poll()
        poll.register(self._fd, select.POLLIN)
        if not poll.poll(max(0, timeout) * 1000):
            return None
        try:
            frame = os.read(self._fd, 512)
        except OSError:
            frame = b""
        if not frame:
            self.close()
            raise DeviceGone("The mouse disconnected from Bluetooth.")
        return frame

    def exchange(self, writes, is_complete, timeout=1.0):
        self._open()
        while self._receive(0) is not None:  # leftovers of an earlier request
            pass
        for frame in writes:
            self._call(self.device.write_path, "WriteValue", GLib.Variant("(aya{sv})", (frame, {"type": GLib.Variant("s", "request")})))
        frames, deadline = [], time.monotonic() + timeout
        while not (frames and is_complete(frames)):
            frame = self._receive(min(self.SILENCE, deadline - time.monotonic()) if frames else deadline - time.monotonic())
            if frame is None:
                break
            frames.append(frame)
        return frames
