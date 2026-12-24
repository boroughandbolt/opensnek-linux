"""Plays animated lighting on devices. Port of SoftwareLightingEngine.swift.

Public methods run on the UI thread. Frames are drawn and sent by the same worker as all other
commands, one at a time, so they cannot interleave with a change to a setting."""

import logging
import time

from .effects import render
from .transport import CommandRejected, OpenSnekError

log = logging.getLogger("opensnek")

FRAME_MS = 1000 / 30
RETRY_MS = 2000        # while the mouse sleeps
REPEAT_SECONDS = 5     # a still picture is sent again this often, in case something else changed the lights
BATTERY_SECONDS = 30
FAILURES = 3
# On a charging dock these mice show their own charging light, which frames would hide.
DOCK_CHARGING = (0x00AB, 0x00A8)


class _Run:
    def __init__(self, mouse, effect, find_battery, now):
        self.mouse, self.effect, self.find_battery, self.started = mouse, effect, find_battery, now
        self.stopped = self.awake = self.sending = False
        self.waiting = False     # the mouse sleeps or cannot be reached
        self.timer = self.remembered = self.shown = self.battery = None
        self.sent_at = self.sampled_at = -1e9
        self.charging = False
        self.failures = 0


class Animator:
    def __init__(self, submit, ui_call, later, cancel, changed, clock=time.monotonic):
        """changed(device, error message or None) is called when an animation starts, waits or ends."""
        self._submit, self._ui_call, self._later, self._cancel = submit, ui_call, later, cancel
        self._changed, self._clock = changed, clock
        self._runs = {}
        self._paused_at = None

    def effect(self, device):
        """The effect playing on a device, or None."""
        run = self._runs.get(device)
        return run and run.effect

    def is_waiting(self, device):
        return device in self._runs and self._runs[device].waiting

    @property
    def devices(self):
        return list(self._runs)

    def start(self, device, mouse, effect, find_battery=lambda: None):
        """Play an effect. On a device already playing one, change it without starting over.
        `find_battery` returns the mouse whose battery level a meter shows."""
        run = self._runs.get(device)
        if run:
            if effect.preset != run.effect.preset:
                run.started = self._clock()
            run.effect = effect
            return
        self._runs[device] = run = _Run(mouse, effect, find_battery, self._clock())
        self._next(device, run)
        self._changed(device, None)

    def stop(self, device, restore=True):
        """Stop, and bring the stored lighting back unless something else is about to set it."""
        run = self._runs.pop(device, None)
        if run is None:
            return
        run.stopped = True
        if run.timer is not None:
            self._cancel(run.timer)
        if restore and run.remembered is not None:
            def job():
                try:
                    run.mouse.restore_lighting(run.remembered)
                except OpenSnekError as error:
                    log.info("could not restore the lighting: %s", error)
            self._submit(job)
        self._changed(device, None)

    def stop_all(self):
        for device in self.devices:
            self.stop(device)

    def pause(self, paused):
        """Send nothing while the screen is locked."""
        if paused and self._paused_at is None:
            self._paused_at = self._clock()
            for run in self._runs.values():
                if run.timer is not None:
                    self._cancel(run.timer)
                    run.timer = None
        elif not paused and self._paused_at is not None:
            away, self._paused_at = self._clock() - self._paused_at, None
            for device, run in self._runs.items():
                run.started += away
                if run.timer is None and not run.sending:
                    self._next(device, run)

    def _next(self, device, run, delay=1):
        if not run.stopped and self._paused_at is None:
            run.timer = self._later(max(1, round(delay)), lambda: self._send(device, run))

    def _send(self, device, run):
        run.timer = None
        if run.stopped:
            return
        run.sending, began = True, self._clock()

        def job():
            error = None
            try:
                self._draw(run)
            except OpenSnekError as problem:
                error = problem
            except Exception as problem:  # a bug must reach the user, not vanish in the worker
                log.exception("animation failed")
                error = problem
            self._ui_call(self._sent, device, run, began, error)

        self._submit(job)

    def _draw(self, run):
        """Runs on the worker."""
        if run.stopped:
            return
        mouse, profile, now = run.mouse, run.mouse.profile, self._clock()
        if not run.awake:
            run.awake, run.shown = mouse.is_awake(), None
            if not run.awake:
                return
            if run.remembered is None:
                run.remembered = mouse.remember_lighting()
        on_dock = getattr(mouse, "product_id", None) in DOCK_CHARGING
        if (on_dock or run.effect.preset == "battery_meter") and now - run.sampled_at >= BATTERY_SECONDS:
            run.sampled_at = now
            try:
                source = run.find_battery()
                percent, run.charging = source.get_battery() if source else (None, None)
                run.battery = percent if percent is not None or source is None else run.battery
            except OpenSnekError as error:
                log.info("no battery level for the animation: %s", error)
        if on_dock and run.charging:
            run.shown = None
            return
        frame = render(run.effect, profile.frame_lights, now - run.started, run.battery)
        if frame != run.shown or now - run.sent_at >= REPEAT_SECONDS:
            mouse.show_frame(frame)
            run.shown, run.sent_at = frame, now

    def _sent(self, device, run, began, error):
        run.sending = False
        if run.stopped:
            return
        waiting = error is None and not run.awake
        if error is None and run.awake:
            run.failures = 0
        elif isinstance(error, OpenSnekError) and not isinstance(error, CommandRejected):
            run.awake, waiting = False, True
        elif error is not None:
            run.failures += 1
            if run.failures >= FAILURES or not isinstance(error, OpenSnekError):
                self.stop(device)
                self._changed(device, f"The lighting effect stopped. {error}")
                return
        if waiting != run.waiting:
            run.waiting = waiting
            self._changed(device, None)
        self._next(device, run, RETRY_MS if waiting else FRAME_MS - (self._clock() - began) * 1000)
