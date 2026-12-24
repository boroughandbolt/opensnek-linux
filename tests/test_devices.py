"""Every supported device, on USB and Bluetooth, against its simulated counterpart."""

import re
import unittest
from pathlib import Path

from opensnek import bindings, bluetooth, protocol
from opensnek.bindings import Binding
from opensnek.bluetooth import BluetoothMouse
from opensnek.device import Mouse, Stages
from opensnek.profiles import ALL_PROFILES, BLUETOOTH_PROFILES, USB_PROFILES
from opensnek.simulator import SimulatedBluetooth, SimulatedTransport
from opensnek.transport import CommandRejected, MouseAsleep


def open_profile(profile):
    sim = (SimulatedBluetooth if profile.bluetooth else SimulatedTransport)(profile)
    return (BluetoothMouse if profile.bluetooth else Mouse)(profile, sim), sim


def key_of(entry):
    """(class, command) of a logged request."""
    return entry[0][:2] if isinstance(entry[0], tuple) else entry[:2]


def every_device(check):
    def test(self):
        for profile in ALL_PROFILES:
            with self.subTest(f"{profile.key} {profile.transport}"):
                check(self, profile, *open_profile(profile))
    return test


class EveryDeviceTests(unittest.TestCase):
    @every_device
    def test_reading_never_writes(self, profile, mouse, sim):
        mouse.read_state()
        mouse.get_live()
        self.assertTrue(all(key_of(entry)[1] & 0x80 for entry in sim.log))

    @every_device
    def test_every_setting_reads_back(self, p, mouse, sim):
        before = mouse.read_state()
        self.assertEqual(before.stages is not None, p.dpi)
        self.assertEqual({b.slot for b in p.buttons}, set(before.raw_buttons))
        if p.dpi:
            pairs = [(400, 900 if p.xy else 400), (6400, 6400), (p.max_dpi, p.max_dpi), (1000, 1000)]
            for active, count in ((2, 4), (0, 2), (0, 1)):
                wanted = Stages.of(active, pairs[:count], before.stages.ids)
                mouse.set_stages(wanted)
                s = mouse.read_state(include_buttons=False)
                self.assertEqual((s.stages.pairs, s.stages.active, (s.dpi, s.dpi_y)), (wanted.pairs, active, pairs[active]))
        for hz in p.poll_rates:
            mouse.set_poll_rate(hz)
            self.assertEqual(mouse.get_poll_rate(), hz)
        if p.power:
            mouse.set_sleep_timeout(600)
            self.assertEqual(mouse.get_sleep_timeout(), 600)
        if p.low_battery:
            mouse.set_low_battery_raw(0x30)
            self.assertEqual(mouse.get_low_battery_raw(), 0x30)
        if p.brightness:
            mouse.set_brightness(100)
            self.assertEqual(mouse.read_state(include_buttons=False).brightness, 100)
        if p.scroll:
            mouse.set_scroll_mode(1)
            mouse.set_scroll_acceleration(True)
            mouse.set_scroll_smart_reel(True)
            s = mouse.read_state(include_buttons=False)
            self.assertEqual((s.scroll_mode, s.scroll_acceleration, s.scroll_smart_reel), (1, True, True))
        for kind in p.lighting_effects:
            effect = {"kind": kind}
            if protocol.LIGHTING_EFFECTS[kind][1]:
                effect["primary"] = (1, 2, 3)
            if protocol.LIGHTING_EFFECTS[kind][2]:
                effect["secondary"] = (4, 5, 6)
            effect.update({"wave": {"wave_direction": 2}, "reactive": {"reactive_speed": 3}}.get(kind, {}))
            mouse.set_lighting(**effect)
            if p.lighting_reads:
                self.assertEqual(mouse.read_state(include_buttons=False).lighting, effect)
        if len(p.zones) > 1 and "static" in p.lighting_effects:
            mouse.set_lighting(kind="static", primary=(1, 2, 3))
            mouse.set_lighting(zone=p.led_ids[-1], kind="static", primary=(7, 8, 9))
            colors = mouse.read_state(include_buttons=False).zone_colors
            self.assertEqual([colors[led] for led in p.led_ids], [(1, 2, 3)] * (len(p.zones) - 1) + [(7, 8, 9)])

    @every_device
    def test_every_button(self, p, mouse, sim):
        before = dict(sim.buttons)
        for button in p.buttons:
            for binding in (Binding("keyboard_simple", 6, 1), Binding("left_click", turbo=True, turbo_rate=60), Binding("clear_layer")):
                mouse.set_button(button.slot, binding)
                raw = {button.slot: mouse.get_button_block(button.slot)}
                decoded = mouse._decode(button.slot, raw[button.slot]) if p.bluetooth else bindings.decode(button.slot, raw[button.slot], p)
                self.assertEqual(decoded, binding)
            changed = {slot for (layer, slot), block in sim.buttons.items() if block != before[layer, slot]}
            self.assertEqual(changed, {button.slot})
            sim.buttons.update(before)
        for button in p.read_only_buttons:
            with self.assertRaises(ValueError):
                mouse.set_button(button.slot, Binding("clear_layer"))

    @every_device
    def test_other_stored_profiles_are_never_changed(self, p, mouse, sim):
        if p.onboard_profiles == 1:
            return
        mouse.activate_onboard(2)

        def others():
            stores = [sim.tables, sim.buttons, sim.leds, sim.effects]
            return [{k: v for k, v in store.items() if (k if isinstance(k, int) else k[0]) in (1, 3)} for store in stores]

        before = others()
        mouse.set_stages(Stages.of(1, [(500, 500), (700, 700)], (1, 2, 3, 4, 5)))
        mouse.set_brightness(10)
        mouse.set_button(4, Binding("clear_layer"))
        if p.lighting_effects:
            mouse.set_lighting(kind="static", primary=(1, 1, 1))
        self.assertEqual(others(), before)
        self.assertEqual((sim.active, mouse.read_state().onboard_names[2]), (2, "Game 2"))
        sim.log.clear()
        with self.assertRaises(CommandRejected):
            mouse.activate_onboard(5)
        self.assertTrue(all(key_of(entry)[1] & 0x80 for entry in sim.log))

    @every_device
    def test_nothing_is_written_when_the_profile_in_use_is_unknown(self, p, mouse, sim):
        if p.onboard_profiles == 1:
            return
        sim.reject.add((0x03, 0x82) if p.bluetooth else (0x05, 0x84))
        for write in (lambda: mouse.set_brightness(9), lambda: mouse.set_button(4, Binding("clear_layer")), lambda: mouse.set_stages(Stages(0, (800,), (1,)))):
            with self.assertRaises(CommandRejected):
                write()
        self.assertTrue(all(key_of(entry)[1] & 0x80 for entry in sim.log))

    @every_device
    def test_asleep(self, p, mouse, sim):
        sim.asleep = True
        with self.assertRaises(MouseAsleep):
            mouse.read_state()


class BasiliskV4Tests(unittest.TestCase):
    def test_unknown_bytes_in_the_dpi_table_survive(self):
        for profile in ALL_PROFILES:
            if profile.is_v4_family:
                mouse, sim = open_profile(profile)
                mouse.set_stages(Stages(0, (500, 600), (1, 2, 3, 4, 5)))
                extra = [sim.tables[1][(7 if profile.bluetooth else 9) + i * 7] for i in range(5)]
                self.assertEqual(extra, [(0xB0 if profile.bluetooth else 0xA0) + i for i in range(5)])

    def test_an_incomplete_table_is_never_written(self):
        for profile in ALL_PROFILES:
            if profile.is_v4_family:
                mouse, sim = open_profile(profile)
                sim.tables = {layer: table[:2] + bytes([9]) * (len(table) - 2) for layer, table in sim.tables.items()}
                before = dict(sim.tables)
                with self.assertRaises(CommandRejected):
                    mouse.set_stages(Stages(0, (500, 600), (1, 2, 3, 4, 5)))
                self.assertEqual(sim.tables, before)


class BluetoothTests(unittest.TestCase):
    def test_frames(self):  # upstream
        frames = bluetooth.request_frames(0x34, (0x0B, 0x04, 1, 0), bytes(38))
        self.assertEqual([len(f) for f in frames], [8, 20, 18])
        self.assertEqual(frames[0].hex(), "342600000b040100")

    def test_unrelated_and_failed_replies(self):
        hello = bytes.fromhex("0100000000000003")  # sent by the mouse on its own after connecting
        good = bytes.fromhex("1002000000000002")
        self.assertIsNone(bluetooth.find_reply([hello], 0x10))
        self.assertFalse(bluetooth.is_complete([hello, good, b"\1"], 0x10))
        self.assertTrue(bluetooth.is_complete([hello, good, b"\1\2"], 0x10))
        self.assertTrue(bluetooth.is_complete([bytes.fromhex("1000000000000003")], 0x10))

    def test_known_payloads(self):  # upstream captures
        mouse, sim = open_profile(BLUETOOTH_PROFILES[0x00AC])
        mouse.set_button(2, Binding("right_click", turbo=True, turbo_rate=0x3E))
        self.assertIn(((8, 4, 1, 2), bytes.fromhex("0102000e030100003e0000".replace("0100003e", "01003e"))), sim.log)
        mouse.set_button(15, Binding("dpi_clutch", clutch_dpi=800))
        self.assertIn(((8, 4, 1, 15), bytes.fromhex("010f0006050503200320")), sim.log)

    def test_interleaved_button_reply(self):  # upstream capture
        mouse, sim = open_profile(BLUETOOTH_PROFILES[0x00AC])
        sim._handle = lambda key, payload: bytes.fromhex("34000e0e03036868000014140000 0000".replace(" ", ""))
        self.assertEqual(mouse.get_button_block(0x34).hex(), "0e036800140000")

    def test_battery_scales(self):
        for product, raw, percent in ((0x00BA, 220, 86), (0x00A9, 0x45, 27), (0x0095, 86, 86), (0x00D5, 0, None)):
            mouse, sim = open_profile(BLUETOOTH_PROFILES[product])
            sim._handle = lambda key, payload: bytes([raw])
            self.assertEqual(mouse.get_battery()[0], percent)

    def test_mouse_is_found_only_when_ready(self):
        from opensnek.bluez import NOTIFY, SERVICE, WRITE, find_devices
        path = "/org/bluez/hci0/dev_AA"
        objects = {
            path: {"org.bluez.Device1": {"Modalias": "bluetooth:v068Ep00BAd0001", "Connected": True}},
            path + "/s1": {"org.bluez.GattService1": {"UUID": SERVICE}},
            path + "/s1/w": {"org.bluez.GattCharacteristic1": {"UUID": WRITE, "Service": path + "/s1"}},
            path + "/s1/n": {"org.bluez.GattCharacteristic1": {"UUID": NOTIFY, "Service": path + "/s1"}},
            "/org/bluez/hci0/dev_BB": {"org.bluez.Device1": {"Modalias": "usb:v046DpB034d0001", "Connected": True}}}
        found = find_devices(objects)
        self.assertEqual([(d.product_id, d.write_path, d.connection) for d in found], [(0x00BA, path + "/s1/w", "Bluetooth")])
        self.assertNotIn("AA", repr(found[0]).replace(path, ""))
        objects[path]["org.bluez.Device1"]["Connected"] = False
        self.assertEqual(find_devices(objects), [])


class PermissionRuleTests(unittest.TestCase):
    def test_rules_open_only_what_is_used(self):
        text = (Path(__file__).parent.parent / "packaging" / "70-opensnek.rules").read_text()
        rules = [line for line in text.splitlines() if line and not line.startswith("#")]
        found = set()
        for line in rules:
            m = re.fullmatch(r'KERNEL=="hidraw\*", SUBSYSTEM=="hidraw", ATTRS\{modalias\}=="usb:v1532p([0-9A-F]{4})\*in0([0-9])", TAG\+="uaccess"', line)
            self.assertTrue(m, line)
            found.add((int(m[1], 16), int(m[2])))
        wanted = {(product, n) for product, p in USB_PROFILES.items() for n in p.control_interfaces + ((1,) if p.dpi_events else ())}
        self.assertEqual(found, wanted)
        self.assertEqual({n for product, n in found if product in (0x0257, 0x0244)}, {2})  # never the ones that carry typing


if __name__ == "__main__":
    unittest.main()
