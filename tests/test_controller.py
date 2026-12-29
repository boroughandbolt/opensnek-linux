import tempfile
import threading
import unittest

from opensnek.bindings import Binding
from opensnek.controller import Controller
from opensnek.device import Mouse
from opensnek.simulator import DEMO_DEVICE, DemoDevice, SimulatedTransport
from opensnek.store import Store
from opensnek.transport import PermissionNeeded


class Harness:
    """Runs the controller with a hand-cranked UI thread and clock."""

    def __init__(self, directory, sim=None):
        self.sim, self.devices = sim or SimulatedTransport(), [DEMO_DEVICE]
        self.calls, self.timers, self.events, self.n = [], {}, [], 0
        self.controller = Controller(Store(directory), lambda: list(self.devices), lambda d: Mouse(d.profile, self.sim),
                                     lambda f, *a: self.calls.append((f, a)), self.later, lambda t: self.timers.pop(t, None))
        self.controller.listen(lambda event, detail: self.events.append((event, detail)))

    def later(self, ms, callback):
        self.n += 1
        self.timers[self.n] = callback
        return self.n

    def settle(self):
        while True:
            for key in list(self.timers):
                callback = self.timers.pop(key, None)
                if callback:
                    callback()
            done = threading.Event()
            self.controller._worker.submit(done.set)
            done.wait(5)
            calls, self.calls[:] = list(self.calls), []
            for function, args in calls:
                function(*args)
            if not calls and not self.timers:
                return

    def start(self):
        self.controller.poll()
        self.settle()
        self.sim.log.clear()
        self.events.clear()
        return self.controller

    def writes(self):
        return [entry for entry in self.sim.log if not entry[1] & 0x80]


class ControllerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        self.h = Harness(self.directory)
        self.c = self.h.start()

    def test_connecting_reads_without_writing(self):
        h = Harness(self.directory)
        h.controller.poll()
        h.settle()
        self.assertEqual(h.controller.status, "ready")
        self.assertEqual(h.writes(), [])

    def test_dragging_a_slider_sends_only_the_last_value(self):
        for dpi in (900, 1000, 1100, 1200):
            self.c.set_stage_value(1, dpi)
        self.h.settle()
        self.assertEqual([w[:2] for w in self.h.writes()], [(4, 6), (4, 5)])
        self.assertEqual(self.h.sim.live[0], 1200)

    def test_adding_a_stage_avoids_duplicates(self):
        self.c.set_stage_count(1)
        self.c.set_stage_value(0, 1600)
        self.c.set_stage_count(3)
        values = self.c.state.stages.values
        self.assertEqual((len(set(values)), values[0]), (3, 1600))
        self.h.settle()
        self.assertEqual(self.c.mouse.get_stages().values, values)

    def test_stage_change_after_unsent_edit_is_not_lost(self):
        self.c.set_stage_value(0, 700)
        self.c.select_stage(0)
        self.h.settle()
        self.assertEqual((self.h.sim.live[0], self.c.mouse.get_stages().active), (700, 0))
        self.c.select_stage(2)
        self.c.set_stage_value(2, 5000)
        self.h.settle()
        self.assertEqual((self.h.sim.live[0], self.c.mouse.get_stages().active), (5000, 2))

    def test_rejected_change_shows_the_real_value_again(self):
        self.h.sim.reject.add((0x00, 0x05))
        self.c.set_value("poll_rate", 125)
        self.h.settle()
        self.assertIn("error", [e for e, _ in self.h.events])
        self.assertEqual(self.c.state.poll_rate, 1000)

    def test_sleep_and_wake(self):
        self.h.sim.asleep = True
        self.c.set_value("poll_rate", 125)
        self.h.settle()
        self.assertEqual(self.c.status, "asleep")
        self.h.sim.asleep = False
        self.c.poll()
        self.h.settle()
        self.assertEqual((self.c.status, self.c.state.poll_rate), ("ready", 1000))

    def test_unplug_and_replug(self):
        self.c.set_value("poll_rate", 125)
        self.h.devices = []
        self.c.poll()
        self.h.settle()
        self.assertEqual((self.c.status, self.h.writes()), ("none", []))
        self.h.devices = [DEMO_DEVICE]
        self.c.poll()
        self.h.settle()
        self.assertEqual(self.c.status, "ready")

    def test_permission_problem_recovers(self):
        h = Harness(self.directory)
        real, blocked = h.sim.exchange, [True]

        def exchange(*args):
            if blocked[0]:
                raise PermissionNeeded("no")
            return real(*args)

        h.sim.exchange = exchange
        h.controller.poll()
        h.settle()
        self.assertEqual(h.controller.status, "permission")
        blocked[0] = False
        h.controller.poll()
        h.settle()
        self.assertEqual(h.controller.status, "ready")

    def test_profile_restores_only_differences(self):
        self.c.save_profile("Work")
        before = self.c.state
        self.c.set_button(4, Binding("keyboard_simple", 6, 1))
        self.c.set_value("sleep_timeout", 900)
        self.h.settle()
        self.h.sim.log.clear()
        self.c.apply_snapshot(self.c.saved_profiles["Work"])
        self.h.settle()
        self.assertEqual(sorted({w[:2] for w in self.h.writes()}), [(2, 0x0C), (7, 3)])
        self.assertEqual((self.c.state.buttons, self.c.state.sleep_timeout), (before.buttons, before.sleep_timeout))

    def test_restore_on_connect_is_opt_in(self):
        self.c.set_value("poll_rate", 500)
        self.h.settle()
        for setting, expected in (("device", 1000), ("restore", 500)):
            self.c.set_on_connect(setting)
            h = Harness(self.directory)  # a mouse that was reset elsewhere
            h.controller.poll()
            h.settle()
            self.assertEqual(h.controller.mouse.get_poll_rate(), expected, setting)

    def test_quitting_sends_unsent_changes(self):
        self.c.set_value("poll_rate", 125)
        self.c.shutdown()
        self.assertEqual(self.h.sim.registers[0x00, 0x05][0], 8)

    def test_dpi_button(self):
        self.c.dpi_event((3200, 3200))
        self.assertEqual(self.c.state.stages.active, 2)
        self.assertEqual(self.h.events, [("dpi", None), ("dpi_button", None)])

    def test_dpi_button_is_told_from_everything_else(self):
        self.c.dpi_event((3200, 3200))
        self.h.events.clear()
        self.c.dpi_event((3200, 3200))  # announced twice
        self.c.dpi_event((450, 450))    # a button that lowers the DPI while held
        self.c.select_stage(0)          # chosen in the window
        self.h.settle()
        self.c.dpi_event(self.c.state.stages.pairs[0])  # the mouse confirms it
        self.assertNotIn(("dpi_button", None), self.h.events)


class SeveralDevicesTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.dock, self.v3 = DemoDevice(0x007E), DemoDevice(0x00AB)
        self.sims = {d: SimulatedTransport(d.profile) for d in (DEMO_DEVICE, self.dock, self.v3)}
        self.h = Harness(directory.name)
        self.h.controller._open_mouse = lambda d: Mouse(d.profile, self.sims[d])
        self.h.devices = [DEMO_DEVICE, self.dock, self.v3]
        self.c = self.h.start()

    def test_switching_sends_unsent_changes_to_the_right_device(self):
        self.c.set_value("poll_rate", 125)
        self.c.select(self.v3)
        self.h.settle()
        self.assertEqual((self.c.device, self.c.status, self.c.state.poll_rate), (self.v3, "ready", 1000))
        self.assertEqual(self.sims[DEMO_DEVICE].registers[0, 5][0], 8)
        self.assertEqual(self.sims[self.v3].registers[0, 5][0], 1)
        self.c.poll()
        self.h.settle()
        self.assertEqual(self.c.device, self.v3)

    def test_device_without_dpi(self):
        self.c.select(self.dock)
        self.h.settle()
        self.assertEqual((self.c.status, self.c.state.stages, self.c.state.lighting), ("ready", None, None))
        self.c.set_lighting(kind="static", primary=(1, 2, 3))
        self.c.save_profile("Desk")
        self.h.settle()
        self.assertEqual(self.sims[self.dock].effects[1, 0][:7], bytes([1, 0, 0, 1, 1, 2, 3]))
        self.c.apply_snapshot(self.c.saved_profiles["Desk"])
        self.c.refresh_live()
        self.h.settle()

    def test_unplugging_one_shows_the_other(self):
        self.h.devices = [self.v3]
        self.c.poll()
        self.h.settle()
        self.assertEqual((self.c.device, self.c.status), (self.v3, "ready"))

    def test_onboard_profile_switches(self):
        self.c.select(self.v3)
        self.h.settle()
        self.c.set_stage_value(0, 700)
        self.c.activate_onboard(2)
        self.h.settle()
        self.assertEqual((self.c.state.onboard_active, self.c.state.stages.values[0]), (2, 800))
        self.sims[self.v3]._activate(1)  # the button under the mouse
        self.c.refresh_live()
        self.h.settle()
        self.assertEqual((self.c.state.onboard_active, self.c.state.stages.values[0]), (1, 700))

    def test_separate_directions_and_zones(self):
        self.c.select(self.v3)
        self.h.settle()
        self.c.save_profile("Even")
        self.c.set_stage_value(1, 900, "y")
        self.c.set_lighting(zone=4, kind="static", primary=(9, 9, 9))
        self.h.settle()
        self.c.save_profile("Split")
        self.assertEqual((self.sims[self.v3].live, self.c.state.stages.pairs[1]), ((1600, 900), (1600, 900)))
        self.c.apply_snapshot(self.c.saved_profiles["Even"])
        self.h.settle()
        self.assertEqual((self.sims[self.v3].live, len(set(self.c.state.zone_colors.values()))), ((1600, 1600), 1))
        self.c.apply_snapshot(self.c.saved_profiles["Split"])
        self.h.settle()
        self.c.reload()
        self.h.settle()
        self.assertEqual((self.c.state.stages.pairs[1], self.c.state.zone_colors[4]), ((1600, 900), (9, 9, 9)))

    def test_an_old_read_does_not_undo_an_edit(self):
        self.c.refresh_live()
        self.c.select_stage(0)
        self.h.settle()
        self.assertEqual((self.c.state.stages.active, self.sims[DEMO_DEVICE].live[0]), (0, 800))


if __name__ == "__main__":
    unittest.main()
