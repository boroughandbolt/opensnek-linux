import json
import tempfile
import unittest
from pathlib import Path

from opensnek import bluez
from opensnek.bindings import Binding, default_block
from opensnek.device import Mouse, Stages
from opensnek.profiles import BASILISK_V3_X
from opensnek.simulator import SimulatedTransport
from opensnek.store import Store, binding_from_json, checked_snapshot, snapshot
from opensnek.transport import CommandRejected, MouseAsleep, discover


class DeviceTests(unittest.TestCase):
    def setUp(self):
        self.sim = SimulatedTransport()
        self.mouse = Mouse(BASILISK_V3_X, self.sim)

    def test_every_setting_reads_back(self):
        m = self.mouse
        m.set_stages(Stages(2, (400, 900, 6400, 18000), (1, 2, 3)))
        m.set_poll_rate(500)
        m.set_sleep_timeout(600)
        m.set_low_battery_raw(0x30)
        m.set_brightness(100)
        m.set_lighting(kind="pulse_dual", primary=(1, 2, 3), secondary=(4, 5, 6))
        m.set_button(4, Binding("keyboard_simple", 6, 1))
        s = m.read_state()
        self.assertEqual((s.dpi, s.stages.values, s.stages.active), (6400, (400, 900, 6400, 18000), 2))
        self.assertEqual((s.poll_rate, s.sleep_timeout, s.low_battery_raw, s.brightness), (500, 600, 0x30, 100))
        self.assertEqual(s.lighting, {"kind": "pulse_dual", "primary": (1, 2, 3), "secondary": (4, 5, 6)})
        self.assertEqual(s.buttons[4], Binding("keyboard_simple", 6, 1))

    def test_reading_never_writes(self):
        self.mouse.read_state()
        self.assertTrue(self.sim.log)
        self.assertTrue(all(cmd & 0x80 for _, cmd, _ in self.sim.log))

    def test_button_write_only_touches_its_slot(self):
        self.mouse.set_button(4, Binding("clear_layer"))
        for (layer, slot), block in self.sim.buttons.items():
            self.assertEqual(block, bytes(7) if slot == 4 else default_block(slot, BASILISK_V3_X))
        self.mouse.set_button(4, Binding())
        self.assertEqual(self.sim.buttons[1, 4], default_block(4, BASILISK_V3_X))
        with self.assertRaises(ValueError):
            self.mouse.set_button(77, Binding("clear_layer"))

    def test_values_are_clamped(self):
        self.mouse.set_stages(Stages(0, (5, 99999), (1, 2)))
        self.assertEqual(self.mouse.get_stages().values, (100, 18000))
        self.mouse.set_sleep_timeout(5)
        self.assertEqual(self.mouse.get_sleep_timeout(), 60)

    def test_asleep_and_rejected(self):
        self.sim.reject.add((0x00, 0x05))
        with self.assertRaises(CommandRejected):
            self.mouse.set_poll_rate(500)
        self.sim.asleep = True
        for action in (self.mouse.read_state, lambda: self.mouse.set_poll_rate(500)):
            with self.assertRaises(MouseAsleep):
                action()

    def test_unsupported_reads_are_left_out(self):
        self.sim.reject |= {(0x0F, 0x84), (0x0F, 0x82), (0x07, 0x81)}
        s = self.mouse.read_state()
        self.assertIsNone(s.brightness)
        self.assertIsNone(s.lighting)
        self.assertIsNone(s.low_battery_raw)


class DiscoveryTests(unittest.TestCase):
    def test_only_razer_usb_control_nodes(self):
        control = bytes.fromhex("0600ff090215002501 7508955ab101".replace(" ", ""))
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            (root / "class").mkdir()
            for i, (usb, ids, descriptor) in enumerate([
                    ("a", "0003:00001532:000000B9", control), ("a", "0003:00001532:000000B9", b"\x85\x05"), ("a", "0003:00001532:000000B9", b"\x05\x01"),
                    ("b", "0003:00001997:00002466", control), ("c", "0005:00001532:000000BA", control)]):
                hid = root / "devices" / usb / f"1-1:1.{i}" / f"hid{i}"
                hid.mkdir(parents=True)
                (hid / "uevent").write_text(f"HID_ID={ids}\nHID_NAME=Thing\n")
                (hid / "report_descriptor").write_bytes(descriptor)
                (root / "class" / f"hidraw{i}").mkdir()
                (root / "class" / f"hidraw{i}" / "device").symlink_to(hid)
            found = discover(root / "class")
        self.assertEqual([(d.control_path, d.event_paths) for d in found], [("/dev/hidraw0", ("/dev/hidraw1",))])

    def test_bluetooth_input_node(self):
        with tempfile.TemporaryDirectory() as root:
            for i, (ids, address, descriptor) in enumerate([
                    ("0005:0000068E:000000BA", "aa:bb:cc:dd:ee:ff", b"\x85\x05"), ("0005:0000068E:000000BA", "11:22:33:44:55:66", b"\x85\x05"),
                    ("0005:0000068E:000000BA", "aa:bb:cc:dd:ee:ff", b"\x05\x01"), ("0003:00001532:000000B9", "aa:bb:cc:dd:ee:ff", b"\x85\x05")]):
                node = Path(root, f"hidraw{i}", "device")
                node.mkdir(parents=True)
                (node / "uevent").write_text(f"HID_ID={ids}\nHID_NAME=Thing\nHID_UNIQ={address}\n")
                (node / "report_descriptor").write_bytes(descriptor)
            self.assertEqual(bluez.input_nodes("AA:BB:CC:DD:EE:FF", root), ("/dev/hidraw0",))
            self.assertEqual(bluez.input_nodes("", root), ())


class StoreTests(unittest.TestCase):
    def test_snapshot_survives_json_and_backup_is_kept(self):
        mouse = Mouse(BASILISK_V3_X, SimulatedTransport())
        mouse.set_button(5, Binding("keyboard_simple", 9, 5, True, 40))
        state = mouse.read_state()
        with tempfile.TemporaryDirectory() as directory:
            store = Store(directory)
            store.device("x")["last"] = snapshot(state)
            store.save()
            last = Store(directory).device("x")["last"]
            self.assertEqual(binding_from_json(last["buttons"]["5"], BASILISK_V3_X), state.buttons[5])
            self.assertEqual(last["stages"], [800, 1600, 3200])
            path = store.backup_buttons_once("x", state.raw_buttons)
            first = path.read_text()
            store.backup_buttons_once("x", {1: bytes(7)})
            self.assertEqual(path.read_text(), first)
            self.assertEqual(len(json.loads(first)), 9)

    def test_tampered_settings_never_reach_the_mouse(self):
        good = {"kind": "keyboard_simple", "hid_key": 6, "modifiers": 1, "turbo": False, "turbo_rate": 142}
        bad = {"stages": [800, 10**9], "active": 0, "poll_rate": "1000", "sleep_timeout": -1, "low_battery_raw": True,
               "brightness": 999, "lighting": {"kind": "static", "primary": [1, 2, 300]},
               "buttons": {"4": good, "5": {**good, "hid_key": 9999}, "77": good, "9": "x", "1": {**good, "kind": "run"}}}
        self.assertEqual(checked_snapshot(bad, BASILISK_V3_X),
                         {"lighting": {"kind": "static"}, "buttons": {4: Binding("keyboard_simple", 6, 1)}})
        for junk in (None, [], "x", 5, {"stages": {}, "buttons": [], "lighting": 3}):
            self.assertEqual(checked_snapshot(junk, BASILISK_V3_X), {"buttons": {}})

    def test_saved_files_are_private(self):
        with tempfile.TemporaryDirectory() as directory:
            store = Store(Path(directory) / "opensnek")
            store.save()
            self.assertEqual((store.directory.stat().st_mode & 0o777, store.path.stat().st_mode & 0o777), (0o700, 0o600))

    def test_corrupt_settings_are_set_aside(self):
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "settings.json").write_text("{nope")
            self.assertEqual(Store(directory).data, {})
            self.assertTrue(Path(directory, "settings.broken.json").exists())


if __name__ == "__main__":
    unittest.main()
