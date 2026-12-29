"""Linux hidraw access: device discovery, feature reports and passive DPI reports."""

import errno
import fcntl
import os
import re
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import protocol
from .profiles import RAZER_VENDOR_ID, USB_PROFILES


class OpenSnekError(Exception):
    """Base error with a message fit for the user."""


class PermissionNeeded(OpenSnekError):
    pass


class DeviceGone(OpenSnekError):
    pass


class MouseAsleep(OpenSnekError):
    pass


class CommandRejected(OpenSnekError):
    pass


@dataclass(frozen=True)
class FoundDevice:
    product_id: int
    name: str
    control_path: str       # hidraw node carrying the 90-byte feature report
    event_paths: tuple      # sibling nodes that may carry DPI-change input reports
    usb_path: str           # sysfs path of the USB device, stable while it stays plugged in
    connection = "USB"

    @property
    def profile(self):
        return USB_PROFILES.get(self.product_id)


def max_feature_report_bytes(descriptor):
    """Largest feature report payload in a HID report descriptor, in bytes."""
    size = count = report_id = i = 0
    stack, bits = [], {}
    while i < len(descriptor):
        prefix = descriptor[i]
        if prefix == 0xFE:  # long item
            if i + 1 >= len(descriptor):
                break
            i += 3 + descriptor[i + 1]
            continue
        length = (0, 1, 2, 4)[prefix & 3]
        value = int.from_bytes(descriptor[i + 1:i + 1 + length], "little")
        tag = prefix & 0xFC
        if tag == 0x74:
            size = value
        elif tag == 0x94:
            count = value
        elif tag == 0x84:
            report_id = value
        elif tag == 0xA4:
            stack.append((size, count, report_id))
        elif tag == 0xB4 and stack:
            size, count, report_id = stack.pop()
        elif tag == 0xB0:
            bits[report_id] = bits.get(report_id, 0) + size * count
        i += 1 + length
    return max(bits.values(), default=0) // 8


def discover(sysfs="/sys/class/hidraw", dev="/dev"):
    """Razer USB devices that expose the 90-byte control report."""
    groups = {}
    try:
        nodes = sorted(Path(sysfs).iterdir(), key=lambda p: (len(p.name), p.name))
    except OSError:
        return []
    for node in nodes:
        try:
            hid = (node / "device").resolve(strict=True)
            uevent = dict(line.split("=", 1) for line in (hid / "uevent").read_text().splitlines() if "=" in line)
            bus, vendor, product = (int(part, 16) for part in uevent["HID_ID"].split(":"))
            descriptor = (hid / "report_descriptor").read_bytes()
        except (OSError, KeyError, ValueError):
            continue
        if bus != 0x03 or vendor != RAZER_VENDOR_ID:
            continue
        usb_path = str(hid.parent.parent)  # <usb device>/<interface>/<hid device>
        group = groups.setdefault(usb_path, {"product": product, "name": uevent.get("HID_NAME", ""), "controls": {}, "events": []})
        path = f"{dev}/{node.name}"
        if max_feature_report_bytes(descriptor) >= protocol.REPORT_LENGTH:
            number = re.search(r"\.(\d+)$", hid.parent.name)
            group["controls"].setdefault(int(number[1]) if number else 0, path)
        elif b"\x85\x05" in descriptor:  # declares report 5, which announces DPI changes
            group["events"].append(path)
    found = []
    for usb_path, group in groups.items():
        controls = group["controls"]
        if not controls:
            continue
        profile = USB_PROFILES.get(group["product"])
        preferred = profile.control_interfaces if profile else ()
        control = next((controls[n] for n in preferred if n in controls), next(iter(controls.values())))
        name = profile.name if profile else group["name"].replace("Razer Razer", "Razer") or f"Razer device {group['product']:04X}"
        found.append(FoundDevice(group["product"], name, control, tuple(group["events"]) if profile and profile.dpi_events else (), usb_path))
    return found


def _ioc(number, length):
    return (3 << 30) | (length << 16) | (ord("H") << 8) | number  # _IOC(_IOC_WRITE | _IOC_READ, 'H', ...)


_WIRE_LENGTH = protocol.REPORT_LENGTH + 1  # leading report ID 0
HIDIOCSFEATURE = _ioc(0x06, _WIRE_LENGTH)
HIDIOCGFEATURE = _ioc(0x07, _WIRE_LENGTH)


def _translate(error):
    if error.errno in (errno.EACCES, errno.EPERM):
        return PermissionNeeded("OpenSnek does not have permission to talk to this mouse.")
    if error.errno in (errno.ENODEV, errno.ENOENT, errno.ENXIO):
        return DeviceGone("The mouse receiver was unplugged.")
    return MouseAsleep("The mouse did not answer. Move it to wake it up.")


class HidrawTransport:
    """Sends one request at a time. A lock file keeps two OpenSnek processes from interleaving."""

    def __init__(self, path):
        self.path = path

    @contextmanager
    def _locked(self):
        directory = os.environ.get("XDG_RUNTIME_DIR") or os.path.expanduser("~/.cache")
        os.makedirs(directory, exist_ok=True)
        with open(os.path.join(directory, f"opensnek-{os.path.basename(self.path)}.lock"), "w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def close(self):
        """Nothing stays open between requests."""

    def exchange(self, report, attempts, delay):
        class_id, cmd_id, txn = report[6], report[7], report[1]
        with self._locked():
            try:
                fd = os.open(self.path, os.O_RDWR | os.O_CLOEXEC)
            except OSError as error:
                raise _translate(error) from error
            try:
                fcntl.ioctl(fd, HIDIOCSFEATURE, b"\x00" + report)
                for _ in range(attempts):
                    time.sleep(delay)
                    buffer = bytearray(_WIRE_LENGTH)
                    try:
                        fcntl.ioctl(fd, HIDIOCGFEATURE, buffer, True)
                    except OSError as error:
                        if error.errno in (errno.ENODEV, errno.ENXIO):
                            raise
                        continue
                    response = bytes(buffer[1:])
                    if response[0] in (0x00, 0x01):  # not processed yet / busy
                        continue
                    if protocol.is_valid_response(response, class_id, cmd_id, txn):
                        return response
            except OSError as error:
                raise _translate(error) from error
            finally:
                os.close(fd)
        return None


def is_profile_switch(report):
    """Input report 05 39, sent when the profile button on a mouse with onboard profiles is pressed."""
    return report[:2] == b"\x05\x39"


def parse_dpi_event(report, max_dpi):
    """Input report 05 02 <x hi> <x lo> <y hi> <y lo>, sent when the DPI button is pressed."""
    if report[:3] == b"\x05\x05\x02":  # over Bluetooth the report number comes twice
        report = report[1:]
    if len(report) < 6 or report[0] != 0x05 or report[1] != 0x02:
        return None
    x, y = report[2] << 8 | report[3], report[4] << 8 | report[5]
    if not (100 <= x <= max_dpi and 100 <= y <= max_dpi):
        return None
    return x, y
