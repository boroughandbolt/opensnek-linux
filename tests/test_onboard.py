"""Creating, renaming and deleting profiles stored on the mouse, on USB and Bluetooth."""

import unittest
from unittest import mock

from opensnek import device, onboard
from opensnek.bindings import Binding
from opensnek.device import Stages
from opensnek.profiles import ALL_PROFILES
from opensnek.transport import CommandRejected, MouseAsleep

from .test_devices import key_of, open_profile

MULTI = [p for p in ALL_PROFILES if p.onboard_profiles > 1]


def every_multi(check):
    def test(self):
        for profile in MULTI:
            with self.subTest(f"{profile.key} {profile.transport}"):
                check(self, profile, *open_profile(profile))
    return test


def contents(sim):
    """Everything stored, per profile."""
    slots = sim.targets if hasattr(sim, "targets") else sim.layers[1:]
    kept = [sim.buttons, sim.leds, sim.effects] + ([sim.wheel] if hasattr(sim, "wheel") else [])
    return {n: (sim.descriptions[n], sim.tables[n], [{i: v for (layer, i), v in d.items() if layer == n} for d in kept]) for n in slots}


class OnboardTests(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(device.time, "sleep")
        patch.start()
        self.addCleanup(patch.stop)

    @every_multi
    def test_create_copies_the_profile_in_use(self, p, mouse, sim):
        mouse.activate_onboard(2)
        mouse.set_stages(Stages.of(1, [(400, 400), (5000, 900 if p.xy else 5000)], (1, 2, 3, 4, 5)))
        mouse.set_button(9, Binding("keyboard_simple", hid_key=6))
        mouse.set_brightness(77)
        if p.scroll:
            mouse.set_scroll_mode(1)
        if "static" in p.lighting_effects:
            mouse.set_lighting(kind="static", primary=(1, 2, 3))
        before, wanted = contents(sim), mouse.read_state()
        self.assertEqual(mouse.create_onboard("  Café Work "), 4)
        after = contents(sim)
        self.assertEqual({n: after[n] for n in before}, before)
        self.assertEqual(mouse.get_onboard_names(), {1: "Default", 2: "Game 2", 3: "Game 3", 4: "Caf Work"})
        self.assertEqual(sim.active, 2)
        mouse.activate_onboard(4)
        got = mouse.read_state()
        self.assertEqual((got.dpi, got.dpi_y), (wanted.dpi, wanted.dpi_y))
        for name in ("raw_buttons", "brightness", "lighting", "zone_colors", "scroll_mode", "scroll_acceleration", "scroll_smart_reel"):
            self.assertEqual(getattr(got, name), getattr(wanted, name), name)
        self.assertEqual(set(got.stages.pairs), set(wanted.stages.pairs))

    @every_multi
    def test_create_fills_free_slots_and_never_replaces(self, p, mouse, sim):
        mouse.delete_onboard(2)
        self.assertEqual([mouse.create_onboard(n) for n in "abc"], [2, 4, 5])
        before = contents(sim)
        with self.assertRaisesRegex(CommandRejected, "All 5 profiles"):
            mouse.create_onboard("d")
        self.assertEqual(contents(sim), before)

    @every_multi
    def test_failed_create_leaves_nothing_behind(self, p, mouse, sim):
        before = contents(sim)
        sim.reject.add((0x08, 0x04) if p.bluetooth else (0x02, 0x0C))  # button writes
        with self.assertRaises(CommandRejected):
            mouse.create_onboard("Half")
        self.assertEqual(contents(sim), before)

    @every_multi
    def test_nothing_is_written_without_a_profile_list(self, p, mouse, sim):
        before = contents(sim)
        sim.reject.add((0x03, 0x80) if p.bluetooth else (0x05, 0x81))
        for change in (lambda: mouse.create_onboard("x"), lambda: mouse.rename_onboard(2, "x"), lambda: mouse.delete_onboard(2)):
            with self.assertRaisesRegex(CommandRejected, "nothing was changed"):
                change()
        self.assertEqual(contents(sim), before)
        self.assertTrue(all(key_of(entry)[1] & 0x80 for entry in sim.log))

    @every_multi
    def test_rename_changes_only_the_name(self, p, mouse, sim):
        sim.descriptions[2] = sim.descriptions[2][:0xB4] + bytes(range(70))
        before = contents(sim)
        mouse.rename_onboard(2, "Shooter")
        after = contents(sim)
        self.assertEqual(after[2][0], before[2][0][:0x10] + b"Shooter".ljust(100, b"\0") + before[2][0][0x74:])
        self.assertEqual((after[1], after[3], after[2][1:]), (before[1], before[3], before[2][1:]))

    @every_multi
    def test_delete(self, p, mouse, sim):
        mouse.activate_onboard(3)
        before = contents(sim)
        mouse.delete_onboard(3)  # the one in use: switches to the first
        self.assertEqual((contents(sim), sim.active), ({n: before[n] for n in (1, 2)}, 1))
        for number in (1, 3, 5):
            with self.assertRaises(CommandRejected):
                mouse.delete_onboard(number)
        self.assertEqual(contents(sim), {n: before[n] for n in (1, 2)})

    @every_multi
    def test_sleeping_mouse(self, p, mouse, sim):
        sim.asleep, before = True, contents(sim)
        with self.assertRaises((MouseAsleep, CommandRejected)):
            mouse.create_onboard("x")
        self.assertEqual(contents(sim), before)

    def test_mice_with_one_profile(self):
        for profile in set(ALL_PROFILES) - set(MULTI):
            mouse, sim = open_profile(profile)
            for change in (lambda: mouse.create_onboard("x"), lambda: mouse.rename_onboard(1, "x"), lambda: mouse.delete_onboard(2)):
                with self.assertRaises(CommandRejected):
                    change()
            self.assertEqual(sim.log, [])

    def test_description(self):
        other = b"ab" * 32
        fresh = onboard.described("Slot 2", other)
        self.assertEqual((len(fresh), fresh[0x10:0x17], fresh[0x74:0xB4]), (250, b"Slot 2\0", other))
        self.assertNotEqual(fresh[:16], bytes(16))
        self.assertEqual(onboard.owner_of(onboard.described("x")), onboard.DEFAULT_OWNER)
        self.assertEqual(onboard.owner_of(onboard.described("x", description=bytes(250))), onboard.DEFAULT_OWNER)
        for bad in ("", "  ", "日本", "\n\0"):
            with self.assertRaises(ValueError):
                onboard.checked_name(bad)
        self.assertEqual(len(onboard.checked_name("x" * 500)), 100)

    def test_write_message_shape(self):  # upstream
        mouse, sim = open_profile(next(p for p in MULTI if not p.bluetooth))
        mouse.rename_onboard(2, "Slot 2")
        pieces = [args for cls, cmd, args in sim.log if (cls, cmd) == (0x05, 0x08)]
        self.assertEqual([(len(a), a[:5].hex()) for a in pieces], [(80, "02000000fa"), (80, "02004b00fa"), (80, "02009600fa"), (80, "0200e100fa")])


if __name__ == "__main__":
    unittest.main()
