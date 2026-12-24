"""Animated lighting: the pictures, the message and the player."""

import unittest

from opensnek import effects
from opensnek.animation import Animator
from opensnek.controller import Controller
from opensnek.effects import PRESETS, Effect, available_presets, effect_from_json, render
from opensnek.profiles import ALL_PROFILES, USB_PROFILES
from opensnek.simulator import DemoDevice, SimulatedTransport
from opensnek.store import Store

from .test_devices import open_profile

V3_PRO, DOCK = USB_PROFILES[0x00AA], USB_PROFILES[0x007E]


class EffectTests(unittest.TestCase):
    def test_hash_is_splitmix64(self):
        self.assertEqual(effects._hash(0), 0xE220A8397B1DCDAF)

    def test_every_preset_draws_valid_colours(self):
        for preset in PRESETS:
            for count in (1, 14):
                for i in range(200):
                    frame = render(Effect.of(preset), count, i * 0.37, battery=i % 101)
                    self.assertEqual(len(frame), count)
                    self.assertTrue(all(type(v) is int and 0 <= v <= 255 for color in frame for v in color))

    def test_battery_meter(self):
        meter = Effect.of("battery_meter")
        self.assertEqual(render(meter, 14, 0, None), ((255,) * 3,) * 2 + ((0,) * 3,) * 12)
        self.assertEqual(render(meter, 14, 0, 100), ((255,) * 3,) * 14)
        half = render(meter, 14, 0, 50)
        self.assertEqual((half[5], half[6], half[7]), ((255,) * 3, (128,) * 3, (0,) * 3))
        self.assertEqual([render(meter, 1, t, 10) for t in (0, 0.6)], [((255, 0, 0),), ((0, 0, 0),)])  # blinks when low
        self.assertEqual(render(meter, 1, 0, 20), ((255, 255, 0),))

    def test_speed_zero_stands_still(self):
        still = Effect.of("aurora").changed(speed=0)
        self.assertEqual(render(still, 14, 1), render(still, 14, 99))

    def test_which_devices(self):  # upstream
        self.assertEqual({p.key: len(available_presets(p)) for p in ALL_PROFILES if p.frame_lights and not p.bluetooth},
                         {"basilisk_v3": 6, "basilisk_v3_pro": 7, "basilisk_v3_35k": 6, "naga_v2_pro": 6, "mouse_dock": 7})
        self.assertFalse(any(p.frame_lights for p in ALL_PROFILES if p.bluetooth))

    def test_message(self):  # upstream
        mouse, sim = open_profile(V3_PRO)
        mouse.show_frame([(i, i + 1, i + 2) for i in range(14)])
        args = sim.log[-1][2]
        self.assertEqual((sim.log[-1][:2], len(args), args[:5], args[-3:]), ((0x0F, 0x03), 47, bytes([1, 0, 0, 13, 0]), bytes([13, 14, 15])))

    def test_saved_effect(self):
        effect = Effect.of("comet_chase").changed(speed=1.5, palette=((1, 2, 3),))
        self.assertEqual(effect_from_json(effect.as_json(), V3_PRO), effect)
        for damaged in (None, [], {}, {"preset": "nope"}, {"preset": ["flame"]}, {"preset": "flame", "speed": "fast", "palette": [[1, 2, 999]], "low": True},
                        {"preset": "flame", "speed": float("nan"), "palette": []}):
            self.assertEqual(effect_from_json(damaged, V3_PRO), Effect.of("flame"))
        self.assertEqual(effect_from_json({"preset": "battery_meter"}, USB_PROFILES[0x0099]), Effect.of("flame"))
        odd = effect_from_json({"preset": "night_rider", "palette": [[1, 2, 3]] * 50, "low": 90, "medium": 5}, V3_PRO)
        self.assertEqual((odd.palette, odd.low, odd.medium), (((1, 2, 3),), 90, 91))


class Bench:
    """Runs everything at once, on a clock that only moves when told."""

    def __init__(self):
        self.now, self.timers, self.n, self.events = 0.0, {}, 0, []
        self.animator = Animator(lambda job: job(), lambda f, *a: f(*a), self.later, lambda t: self.timers.pop(t, None),
                                 lambda device, error: self.events.append(error), clock=lambda: self.now)

    def later(self, ms, callback):
        self.n += 1
        self.timers[self.n] = (self.now + ms / 1000, callback)
        return self.n

    def run(self, seconds):
        end = self.now + seconds
        while self.timers:
            key, (due, callback) = min(self.timers.items(), key=lambda item: item[1][0])
            if due > end:
                break
            del self.timers[key]
            self.now = max(self.now, due)
            callback()
        self.now = end


def frames(sim):
    return [entry for entry in sim.log if entry[:2] == (0x0F, 0x03)]


class AnimatorTests(unittest.TestCase):
    def setUp(self):
        self.b = Bench()
        self.mouse, self.sim = open_profile(V3_PRO)
        self.play = lambda effect=Effect.of("scrolling_rainbow"), **more: self.b.animator.start("mouse", self.mouse, effect, **more)

    def test_thirty_frames_a_second_and_nothing_stored(self):
        stored = {k: v for k, v in self.sim.effects.items() if k[0]}
        self.play()
        self.b.run(10)
        self.assertAlmostEqual(len(frames(self.sim)), 300, delta=12)
        self.assertEqual({cmd for cls, cmd, _ in self.sim.log if not cmd & 0x80}, {0x03})
        self.assertEqual({k: v for k, v in self.sim.effects.items() if k[0]}, stored)
        self.b.animator.stop("mouse")
        self.assertIsNone(self.sim.frame)
        self.assertEqual((self.b.timers, self.b.animator.devices), ({}, []))

    def test_stop_brings_back_lighting_on_mice_without_stored_profiles(self):
        self.mouse, self.sim = open_profile(USB_PROFILES[0x007E])
        self.play()
        self.b.run(1)
        self.b.animator.stop("mouse")  # the dock cannot report its lighting, so there is nothing to bring back
        self.assertEqual([e for e in self.sim.log if e[:2] == (0x0F, 0x02)], [])

    def test_still_pictures_are_rarely_sent(self):
        self.play(Effect.of("aurora").changed(speed=0))
        self.b.run(20)
        self.assertLessEqual(len(frames(self.sim)), 5)

    def test_sleeping_mouse_is_left_alone_until_it_wakes(self):
        self.play()
        self.b.run(1)
        self.sim.asleep = True
        self.b.run(1)
        self.assertTrue(self.b.animator.is_waiting("mouse"))
        count = len(self.sim.log)
        self.b.run(20)
        self.assertLessEqual(len(self.sim.log) - count, 12)
        self.sim.asleep = False
        self.b.run(4)
        self.assertFalse(self.b.animator.is_waiting("mouse"))
        self.assertIsNotNone(self.sim.frame)
        self.assertEqual([e for e in self.b.events if e], [])

    def test_refused_frames_end_it_with_a_message(self):
        self.sim.reject.add((0x0F, 0x03))
        self.play()
        self.b.run(5)
        self.assertEqual((len(frames(self.sim)), self.b.animator.devices), (3, []))
        self.assertRegex(self.b.events[-1], "stopped")

    def test_pause_sends_nothing_and_never_doubles(self):
        self.play()
        self.b.run(1)
        self.b.animator.pause(True)
        count = len(self.sim.log)
        self.b.run(60)
        self.assertEqual(len(self.sim.log), count)
        for paused in (False, True, False, False):
            self.b.animator.pause(paused)
        self.assertEqual(len(self.b.timers), 1)
        self.b.run(1)
        self.assertAlmostEqual(len(self.sim.log) - count, 30, delta=3)

    def test_battery_is_read_rarely(self):
        self.play(Effect.of("battery_meter"), find_battery=lambda: self.mouse)
        self.b.run(100)
        self.assertEqual(len([e for e in self.sim.log if e[:2] == (0x07, 0x80)]), 4)

    def test_charging_light_on_the_dock_is_not_hidden(self):
        self.mouse.product_id = 0x00AB
        self.mouse.get_battery = lambda: (50, True)
        self.play(find_battery=lambda: self.mouse)
        self.b.run(5)
        self.assertEqual(frames(self.sim), [])
        self.mouse.get_battery = lambda: (60, False)
        self.b.run(30)
        self.assertTrue(frames(self.sim))


class ControllerEffectTests(unittest.TestCase):
    """The parts of the controller that start and stop effects."""

    def setUp(self):
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.b, self.device, self.folder = Bench(), DemoDevice(0x00AA), folder.name
        self.sim, self.found = SimulatedTransport(V3_PRO), [self.device]
        self.c = self.make()
        self.c.poll()
        self.b.run(0.01)

    def make(self):
        from opensnek.device import Mouse

        class Now:  # runs jobs at once instead of on a thread
            def submit(self, job):
                job()

            def shutdown(self, wait):
                pass

        c = Controller(Store(self.folder), lambda: list(self.found), lambda d: Mouse(d.profile, self.sim),
                       lambda f, *a: f(*a), self.b.later, lambda t: self.b.timers.pop(t, None))
        c._worker.shutdown()
        c._worker = Now()
        c.animator._submit, c.animator._clock = c._worker.submit, lambda: self.b.now
        return c

    def test_play_change_stop(self):
        c = self.c
        self.assertFalse(c.effect_running)
        c.start_effect()
        self.b.run(1)
        self.assertTrue(c.effect_running and self.sim.frame)
        c.set_effect(preset="night_rider")
        self.b.run(1)
        self.assertTrue(all(g == b == 0 for _, g, b in self.sim.frame))
        c.stop_effect()
        self.assertIsNone(self.sim.frame)
        self.assertEqual(Store(self.folder).device("basilisk_v3_pro")["effect"]["preset"], "night_rider")

    def test_onboard_lighting_takes_over(self):
        self.c.set_effect_on_connect(True)
        self.c.start_effect()
        self.b.run(1)
        self.c.set_lighting(kind="static", primary=(9, 9, 9))
        self.b.run(2)
        self.assertEqual((self.c.effect_running, self.c.effect_on_connect, self.sim.frame), (False, False, None))
        self.assertEqual(self.sim.effects[1, 1][4:7], bytes([9, 9, 9]))

    def test_unplugging_and_returning(self):
        self.c.start_effect()
        self.b.run(1)
        self.found.clear()
        self.c.poll()
        self.assertEqual(self.c.animator.devices, [])
        self.found.append(self.device)
        self.c.poll()
        self.b.run(1)
        self.assertTrue(self.c.effect_running)

    def test_play_on_connect_after_a_restart(self):
        self.c.set_effect(preset="aurora")
        self.c.set_effect_on_connect(True)
        self.c.shutdown()
        c = self.make()
        c.poll()
        self.b.run(1)
        self.assertEqual((c.effect_running, c.effect.preset), (True, "aurora"))
        c.shutdown()
        self.assertIsNone(self.sim.frame)

    def test_dock_shows_the_battery_of_a_usb_mouse(self):
        dock = DemoDevice(0x007E)
        self.found[:] = [dock, DemoDevice(0x00AC, "Bluetooth"), self.device]
        self.c.poll()
        self.assertEqual(self.c.battery_source(dock), self.device)

    def test_busy_message_always_ends(self):
        c, seen = self.c, []
        c.listen(lambda event, detail: seen.append(detail) if event == "busy" else None)
        c.create_onboard("Work")
        self.assertEqual(seen, ["Creating the profile…", None])
        self.sim.reject.add((0x05, 0x03))
        c.delete_onboard(4)
        self.assertEqual(seen[2:], ["Deleting the profile…", None])

    def test_onboard_tools(self):
        c = self.c
        c.create_onboard("Work")
        self.assertEqual((c.state.onboard_active, c.state.onboard_names[4]), (4, "Work"))
        c.rename_onboard(4, "Play")
        self.assertEqual(c.state.onboard_names[4], "Play")
        c.delete_onboard(4)
        self.assertEqual((c.state.onboard_active, set(c.state.onboard_names)), (1, {1, 2, 3}))


if __name__ == "__main__":
    unittest.main()
