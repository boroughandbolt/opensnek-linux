"""Expected values marked "upstream" are copied from OpenSnek's Swift tests."""

import unittest

from opensnek import bindings, protocol, profiles
from opensnek.bindings import Binding
from opensnek.device import Stages, parse_stages, resolve_active, stage_write_args
from opensnek.transport import HIDIOCGFEATURE, HIDIOCSFEATURE, max_feature_report_bytes, parse_dpi_event

V3X = profiles.BASILISK_V3_X


def reply(cls, cmd, args, status=2, txn=0x1F):
    r = bytearray(protocol.create_report(txn, cls, cmd, len(args), args))
    r[0] = status
    return bytes(r)


class ReportTests(unittest.TestCase):
    def test_layout_and_crc(self):
        r = protocol.create_report(0x1F, 0x07, 0x80, 2, [0x01, 0xF0])
        self.assertEqual((len(r), r[1], r[5], r[6], r[7], r[8], r[9]), (90, 0x1F, 2, 7, 0x80, 1, 0xF0))
        self.assertEqual(r[88], 2 ^ 7 ^ 0x80 ^ 1 ^ 0xF0)

    def test_transaction_id_must_match(self):  # upstream
        self.assertTrue(protocol.is_valid_response(reply(7, 0x80, [1, 0xF0]), 7, 0x80, 0x1F))
        self.assertFalse(protocol.is_valid_response(reply(7, 0x80, [1, 0xF0], txn=0x3F), 7, 0x80, 0x1F))

    def test_corrupt_reply_is_rejected(self):
        r = bytearray(reply(7, 0x80, [1, 0xF0]))
        r[9] ^= 1
        self.assertFalse(protocol.is_valid_response(bytes(r), 7, 0x80, 0x1F))

    def test_battery(self):  # upstream
        self.assertEqual(protocol.parse_battery_percent(reply(7, 0x80, [0, 0x7D])), 49)
        self.assertIs(protocol.parse_charging(reply(7, 0x84, [0, 1])), True)
        self.assertIs(protocol.parse_charging(reply(7, 0x84, [0, 0])), False)
        self.assertIsNone(protocol.parse_charging(reply(7, 0x84, [0, 0xFF])))
        self.assertIsNone(protocol.parse_charging(reply(7, 0x84, [0, 1], status=3)))

    def test_lighting_round_trip(self):
        cases = [dict(kind="off"), dict(kind="static", primary=(1, 2, 3)), dict(kind="spectrum"),
                 dict(kind="wave", wave_direction=2), dict(kind="reactive", primary=(4, 5, 6), reactive_speed=3),
                 dict(kind="pulse_random"), dict(kind="pulse_single", primary=(7, 8, 9)),
                 dict(kind="pulse_dual", primary=(1, 2, 3), secondary=(4, 5, 6))]
        self.assertEqual({c["kind"] for c in cases}, set(V3X.lighting_effects))
        for case in cases:
            with self.subTest(case["kind"]):
                args = protocol.lighting_effect_args(**case)
                self.assertEqual(protocol.parse_lighting_effect(reply(0x0F, 0x82, args + [0] * (12 - len(args)))), case)

    def test_ioctl_numbers(self):
        self.assertEqual((HIDIOCSFEATURE, HIDIOCGFEATURE), (0xC05B4806, 0xC05B4807))


class DescriptorTests(unittest.TestCase):
    # Read from the receiver (1532:00B9) on this project's Linux machine.
    MOUSE = bytes.fromhex(
        "05010902a1010901a1000509190129051500250175019505810275019 50b810306 00ff050c0a38021581257f750895018106"
        "05010938 1581257f750895018106 09300931160180 26ff7f751095028106c0 0600ff090215002501 7508955ab101c0".replace(" ", ""))
    KEYBOARD = bytes.fromhex("05010906a101050719e029e71500250175019508810281011900 2aff00150026ff00750895068100"
                             "0508190129031500250175019503910295059101c0".replace(" ", ""))

    def test_finds_control_interface(self):
        self.assertEqual(max_feature_report_bytes(self.MOUSE), 90)
        self.assertEqual(max_feature_report_bytes(self.KEYBOARD), 0)

    def test_truncated_descriptor_does_not_crash(self):
        for end in range(len(self.MOUSE)):
            max_feature_report_bytes(self.MOUSE[:end])


class DpiTests(unittest.TestCase):
    def test_stage_parsing(self):  # upstream
        r = reply(4, 0x86, [1, 2, 2, 1, 3, 0x20, 3, 0x20, 0, 0, 2, 6, 0x40, 6, 0x40, 0, 0])
        self.assertEqual(parse_stages(r, V3X), Stages(1, (800, 1600), (1, 2)))

    def test_active_stage_uses_live_dpi_only_when_unique(self):  # upstream
        self.assertEqual(resolve_active(Stages(0, (800, 1600, 3200), (1, 2, 3)), (3200, 3200)), 2)
        self.assertEqual(resolve_active(Stages(0, (800, 3200, 3200), (1, 2, 3)), (3200, 3200)), 0)

    def test_stage_write_always_has_five_rows(self):
        args = stage_write_args(Stages(1, (800, 1600), (1, 2)), V3X)
        self.assertEqual(len(args), 0x26)
        self.assertEqual(args[:3], [1, 2, 2])
        self.assertEqual([args[3 + i * 7] for i in range(5)], [1, 2, 3, 4, 5])
        self.assertEqual([args[4 + i * 7] << 8 | args[5 + i * 7] for i in range(5)], [800, 1600, 1600, 1600, 1600])

    def test_passive_event(self):  # upstream
        self.assertEqual(parse_dpi_event(bytes([5, 2, 3, 0x20, 3, 0x20, 0, 0]), 18000), (800, 800))
        self.assertEqual(parse_dpi_event(bytes([5, 5, 2, 3, 0x20, 3, 0x20, 0, 0]), 18000), (800, 800))  # Bluetooth
        self.assertIsNone(parse_dpi_event(bytes([5, 5, 0x10, 0, 0, 0, 0, 0, 0]), 18000))  # Bluetooth, sent all the time while the mouse moves
        self.assertIsNone(parse_dpi_event(bytes([1, 2, 3, 0x20, 3, 0x20]), 18000))
        self.assertIsNone(parse_dpi_event(bytes([5, 2, 0xFF, 0xFF, 0xFF, 0xFF]), 18000))

    def test_slider_scale(self):
        self.assertEqual(profiles.slider_markers(18000), [100, 2000, 10000, 18000])
        self.assertEqual(profiles.slider_markers(30000), [100, 2000, 10000, 20000, 30000])
        for dpi in (100, 800, 1600, 2000, 3250, 10000, 12000, 18000):
            self.assertEqual(profiles.position_to_dpi(profiles.dpi_to_position(dpi, 18000), 18000), dpi)

    def test_threshold_percent(self):
        self.assertEqual([profiles.threshold_percent(r) for r in (0x0C, 0x26, 0x3F)], [5, 15, 25])


class BindingTests(unittest.TestCase):
    def test_captured_replies_from_this_mouse_model(self):  # upstream capture, 1532:00B9
        tails = {0x01: [1, 1, 1, 1, 0, 0, 0, 0], 0x04: [1, 1, 1, 4, 0, 0, 0, 0], 0x0A: [1, 1, 1, 0x0A, 0, 0, 0, 0],
                 0x60: [1, 6, 1, 6, 0, 0, 0, 0], 0x39: [0, 2, 2, 0, 6, 0, 0, 0]}
        for slot, tail in tails.items():
            with self.subTest(slot=slot):
                r = bytes([2, 0x1F, 0, 0, 0, 0x0A, 2, 0x8C, 1, slot] + tail + [0] * (80 - len(tail)))
                block = bindings.extract_block(r, 1, slot, V3X)
                self.assertEqual(block, bytes(tail[1:8]))
                self.assertEqual(bindings.decode(slot, block, V3X).kind, "keyboard_simple" if slot == 0x39 else "default")

    def test_flagless_keyboard_shortcut(self):  # upstream
        expected = bytes([2, 2, 8, 0x2F, 0, 0, 0])
        r = bytes([2, 0x1F, 0, 0, 0, 9, 2, 0x8C, 1, 4]) + expected + bytes(73)
        self.assertEqual(bindings.extract_block(r, 1, 4, V3X), expected)
        self.assertEqual(bindings.decode(4, expected, V3X), Binding("keyboard_simple", 0x2F, 8))

    def test_wrong_slot_echo_is_rejected(self):  # upstream
        self.assertIsNone(bindings.extract_block(bytes([2, 0x1F, 0, 0, 0, 0x0A, 2, 0x8C, 1, 0x35]) + bytes(80), 1, 0x60, V3X))

    def test_unknown_action_is_not_guessed(self):  # upstream
        self.assertIsNone(bindings.decode(4, bytes([0x0C, 1, 0x39, 0, 0, 0, 0]), V3X))

    def test_hypershift_slot(self):  # upstream
        self.assertEqual(bindings.decode(57, bytes([0x0C, 1, 0x39, 0, 0, 0, 0]), V3X).kind, "default")
        self.assertEqual(bindings.encode(57, Binding("keyboard_simple", 6), V3X), bytes([2, 2, 0, 6, 0, 0, 0]))

    def test_every_action_round_trips(self):
        for profile in profiles.ALL_PROFILES:
            for button in profile.buttons:
                for kind in bindings.available_kinds(button.slot, profile):
                    for on in {False, bindings.KINDS[kind][3]}:
                        binding = Binding(kind, turbo=on, turbo_rate=77 if on else bindings.DEFAULT_TURBO_RATE)
                        block = bindings.encode(button.slot, binding, profile)
                        decoded = bindings.decode(button.slot, block, profile)
                        with self.subTest(profile=profile.key, slot=button.slot, kind=kind, turbo=on):
                            self.assertEqual(len(block), 7)
                            if decoded.kind == "default":
                                self.assertEqual(block, bindings.encode(button.slot, Binding(), profile))
                            elif kind in ("scroll_left", "scroll_right") and decoded.turbo and not on:
                                self.assertEqual(decoded.kind, kind)  # tilting always repeats on these mice
                            elif profile.key == "naga_pro" and on and kind in ("scroll_up", "scroll_down"):
                                self.assertIn(decoded.kind, ("scroll_left", "scroll_right"))  # one code for both on this mouse
                            else:
                                self.assertEqual(decoded, binding)

    def test_factory_settings_read_as_default(self):
        for profile in profiles.ALL_PROFILES:
            for button in profile.buttons:
                block = bindings.default_block(button.slot, profile)
                if block:
                    self.assertEqual(bindings.decode(button.slot, block, profile), Binding(), (profile.key, button.slot))

    def test_clutch(self):  # upstream capture: 400 DPI is 06 05 05 01 90 01 90
        v3 = profiles.USB_PROFILES[0x00AB]
        self.assertEqual(bindings.encode(15, Binding(), v3).hex(), "06050501900190")
        self.assertEqual(bindings.decode(4, bytes.fromhex("06050503200320"), v3), Binding("dpi_clutch", clutch_dpi=800))
        self.assertIsNone(bindings.decode(4, bytes.fromhex("06050503200320"), V3X))

    def test_modifier_alone(self):
        block = bindings.encode(4, Binding("keyboard_simple", 0xE1, 0x01), V3X)
        self.assertEqual(block, bytes([2, 2, 3, 0, 0, 0, 0]))
        self.assertEqual(bindings.encode(4, bindings.decode(4, block, V3X), V3X), block)

    def test_turbo_scale(self):
        self.assertEqual((bindings.turbo_to_presses(1), bindings.turbo_to_presses(255)), (20, 1))
        for presses in range(1, 21):
            self.assertEqual(bindings.turbo_to_presses(bindings.presses_to_turbo(presses)), presses)


if __name__ == "__main__":
    unittest.main()
