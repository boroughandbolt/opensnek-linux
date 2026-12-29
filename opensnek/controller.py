"""Connects the window to the mouse: discovery, background I/O, delayed writes and saved profiles.

Knows nothing about GTK. All public methods run on the UI thread; mouse I/O runs on one worker."""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

from .animation import Animator
from .device import Stages, resolve_active
from .effects import Effect, effect_from_json
from .profiles import MAX_STAGES, PREFERRED_STAGES
from .store import SETTINGS, checked_snapshot, snapshot
from .transport import CommandRejected, DeviceGone, MouseAsleep, OpenSnekError, PermissionNeeded

log = logging.getLogger("opensnek")

DPI_MS, STAGE_MS, SETTING_MS = 320, 80, 240


class Controller:
    def __init__(self, store, discover, open_mouse, ui_call, later, cancel):
        self.store = store
        self._discover, self._open_mouse = discover, open_mouse
        self._ui_call, self._later, self._cancel = ui_call, later, cancel
        self._worker = ThreadPoolExecutor(1, thread_name_prefix="opensnek-device")
        self._listeners = []
        self._saving = None     # timer for writing preferences
        self._pending = {}      # key -> (timer, job)
        self._generation = 0    # bumped on device change so late replies are dropped
        self._edits = 0         # bumped on every change so an older read cannot undo it on screen
        self._busy_reading = self._busy_watching = False
        self.animator = Animator(self._worker.submit, ui_call, later, cancel, self._animation_changed)
        self._interrupted = {}  # settings key -> effect of a device unplugged while it played
        self.devices = []
        self.device = None      # the one shown in the window
        self.mouse = None
        self.state = None
        self.status = "none"    # none, permission, loading, asleep, unsupported, ready
        self.stage_memory = [(v, v) for v in PREFERRED_STAGES]

    # -- listeners

    def listen(self, callback):
        """callback(event, detail) with event in state, devices, dpi, dpi_button, battery, buttons, effect, busy, error, saved."""
        self._listeners.append(callback)

    def _emit(self, event, detail=None):
        for callback in list(self._listeners):
            callback(event, detail)

    # -- connection

    def poll(self):
        """Called every couple of seconds: notices plugging, unplugging and waking up."""
        devices = self._discover()
        before, self.devices = self.devices, devices
        if self.device not in devices:
            supported = [d for d in devices if d.profile]
            self._connect((supported or devices or [None])[0])
        elif self.status in ("asleep", "permission") and not self._busy_reading:
            self.reload()
        if devices != before:
            self._follow_effects(before)
            self._emit("devices")

    def select(self, device):
        """Show another connected device."""
        if device != self.device and device in self.devices:
            if self._pending and self.state:
                self.prefs["last"] = snapshot(self.state)
                self._save()
            self._flush()
            self._connect(device)

    def _connect(self, device):
        if device is None and self.device is None:
            return
        self._drop_pending()
        self._generation += 1
        self._busy_reading = self._busy_watching = False
        if self.mouse:
            self._worker.submit(self.mouse.transport.close)
        self.device, self.state, self.mouse = device, None, None
        if device is None:
            self.status = "none"
        elif device.profile is None:
            self.status = "unsupported"
        else:
            self.status = "loading"
            self.stage_memory = [(v, v) for v in map(device.profile.clamp_dpi, PREFERRED_STAGES)]
            self.mouse = self._open_mouse(device)
            self.reload()
        self._emit("busy", None)  # results for the previous device no longer arrive
        self._emit("state")

    @property
    def prefs(self):
        return self.store.device(self.device.profile.settings_key)

    def reload(self):
        mouse, first, edits = self.mouse, self.state is None, self._edits
        self._busy_reading = True

        def job():
            state = mouse.read_state()
            if first:
                self.store.backup_buttons_once(mouse.profile.settings_key, state.raw_buttons)
            return state

        def done(state):
            self._busy_reading = False
            if self._edits != edits:  # a change made while this read was running is newer than what it read
                return
            self.state, self.status = state, "ready"
            if state.stages:
                self.stage_memory[:len(state.stages.pairs)] = state.stages.pairs
            self._emit("state")
            if first and self.prefs.get("on_connect") == "restore" and self.prefs.get("last"):
                self.apply_snapshot(self.prefs["last"], lighting=not self.effect_running)

        self._run(job, done, self._read_failed)

    def _read_failed(self, error):
        self._busy_reading = False
        if isinstance(error, DeviceGone):
            self._connect(None)
            return
        known = {PermissionNeeded: "permission", MouseAsleep: "asleep"}.get(type(error))
        if known is None and (self.state is None or self.status != "ready"):
            known = "asleep"  # keep trying, but say what happened the first time
            if self.status != known:
                self._emit("error", str(error))
        elif known is None:
            self._emit("error", str(error))
        if known and known != self.status:
            self.status = known
            self._emit("state")

    def refresh_battery(self):
        if self.status != "ready" or self._pending or not self.mouse.profile.power:
            return

        def done(result):
            percent, charging = result
            if percent is not None and self.state:
                self.state = replace(self.state, battery=percent, charging=charging)
                self._emit("battery")

        self._run(self.mouse.get_battery, done, lambda error: None)

    # -- changes made on the mouse itself

    def refresh_live(self):
        """Ask for the DPI in use. For mice that do not announce it when their DPI button is pressed."""
        if self.status != "ready" or self._pending or self._busy_reading or self._busy_watching or not self.state.stages:
            return
        self._busy_watching, edits = True, self._edits

        def done(live):
            self._busy_watching = False
            if self._edits != edits or self.status != "ready":
                return
            if live.onboard_active and live.onboard_active != self.state.onboard_active:
                self.reload()
            elif live.dpi:
                self.dpi_event(live.dpi, live.active)

        def failed(error):
            self._busy_watching = False
            if isinstance(error, DeviceGone):
                self._connect(None)

        self._run(self.mouse.get_live, done, failed)

    def dpi_event(self, pair, active=None):
        """The mouse now uses this DPI."""
        if self.status != "ready" or not self.state.stages or "dpi" in self._pending or "stage" in self._pending:
            return
        if not self.mouse.profile.xy:
            pair = (pair[0], pair[0])
        stages = self.state.stages
        if active is None or active >= len(stages.pairs) or stages.pairs[active] != tuple(pair):
            active = resolve_active(stages, pair)
        changed = active != stages.active
        self.state = replace(self.state, dpi=pair[0], dpi_y=pair[1], stages=replace(stages, active=active))
        if changed:
            self._emit("dpi")
            self._emit("dpi_button")

    def onboard_event(self):
        """The profile button on the mouse was pressed."""
        if self.status == "ready" and self.mouse.profile.onboard_profiles > 1 and not self._pending and not self._busy_reading:
            self.reload()

    # -- running work

    def _run(self, job, done, failed):
        generation = self._generation

        def deliver(callback, value):
            if generation == self._generation:
                callback(value)

        def work():
            try:
                result = job()
            except OpenSnekError as error:
                self._ui_call(deliver, failed, error)
            except Exception as error:  # a bug must reach the user, not vanish in the worker
                log.exception("mouse command failed")
                self._ui_call(deliver, failed, OpenSnekError(f"Unexpected problem: {error}"))
            else:
                self._ui_call(deliver, done, result)

        self._worker.submit(work)

    def _schedule(self, key, delay, job):
        """Send `job` after `delay` ms, replacing an unsent change to the same setting."""
        self._forget(key)
        self._pending[key] = (self._later(delay, lambda: self._send(key)), job)

    def _forget(self, key):
        if key in self._pending:
            self._cancel(self._pending.pop(key)[0])

    def _send(self, key):
        if key not in self._pending:
            return
        _, job = self._pending.pop(key)
        self._run(job, lambda _: self._write_succeeded(), self._write_failed)

    def _flush(self):
        """Send changes still waiting for their delay."""
        for key in list(self._pending):
            self._cancel(self._pending[key][0])
            self._send(key)

    def _write_succeeded(self):
        self.prefs["last"] = snapshot(self.state)
        self._save()
        self._emit("saved")

    def _write_failed(self, error):
        if isinstance(error, DeviceGone):
            self._connect(None)
            return
        self._emit("error", str(error))
        if isinstance(error, CommandRejected):
            self.reload()  # show what the mouse really has
        elif isinstance(error, (PermissionNeeded, MouseAsleep)):
            self._read_failed(error)

    def _save(self):
        try:
            self.store.save()
        except OSError as error:
            self._emit("error", f"Could not save settings on this computer: {error.strerror}")

    def _drop_pending(self):
        for key in list(self._pending):
            self._forget(key)

    def shutdown(self):
        """Send changes still waiting for their delay, then stop."""
        self._flush()
        self.animator.stop_all()
        if self._saving is not None:
            self._cancel(self._saving)
            self._save()
        if self.mouse:
            self._worker.submit(self.mouse.transport.close)
        self._worker.shutdown(wait=True)

    # -- edits: update what is shown now, send shortly after

    def _set(self, **changes):
        self._edits += 1
        self.state = replace(self.state, **changes)

    def _set_stages(self, stages):
        x, y = stages.pairs[stages.active]
        self._set(stages=stages, dpi=x, dpi_y=y)

    def _stages_changed(self, stages):
        self._set_stages(stages)
        mouse = self.mouse
        self._forget("stage")  # the full write below covers it
        self._schedule("dpi", DPI_MS, lambda: mouse.set_stages(stages))

    def set_stage_value(self, index, dpi, axis=None):
        """`axis` is "x" or "y" to change one direction only."""
        dpi, stages = self.mouse.profile.clamp_dpi(dpi), self.state.stages
        x, y = stages.pairs[index]
        pairs = list(stages.pairs)
        pairs[index] = self.stage_memory[index] = (x if axis == "y" else dpi, y if axis == "x" else dpi)
        self._stages_changed(Stages.of(stages.active, pairs, stages.ids))

    def set_stage_count(self, count):
        stages = self.state.stages
        count = max(1, min(MAX_STAGES, count))
        pairs = list(stages.pairs[:count])
        while len(pairs) < count:
            pair = self.stage_memory[len(pairs)]
            if pair in pairs:  # a duplicate would make the active stage ambiguous
                pair = next(((v, v) for v in PREFERRED_STAGES if (v, v) not in pairs), pair)
            pairs.append(tuple(map(self.mouse.profile.clamp_dpi, pair)))
        self._stages_changed(Stages.of(min(stages.active, count - 1), pairs, stages.ids))
        self._emit("dpi")

    def select_stage(self, index):
        if index == self.state.stages.active:
            return
        stages = replace(self.state.stages, active=index)
        if "dpi" in self._pending:
            self._stages_changed(stages)
        else:
            self._set_stages(stages)
            mouse = self.mouse
            self._schedule("stage", STAGE_MS, lambda: mouse.select_stage(stages))
        self._emit("dpi")

    def set_value(self, name, value):
        """Any of store.SETTINGS."""
        write = getattr(self.mouse, f"set_{name}")
        self._set(**{name: value})
        self._schedule(name, SETTING_MS, lambda: write(value))

    def set_lighting(self, zone=None, **effect):
        """`zone` is the LED to give a static colour of its own."""
        mouse, profile, key = self.mouse, self.mouse.profile, "lighting"
        if profile.frame_lights:  # the stored lighting takes over from an animation
            self.animator.stop(self.device, restore=False)
            self.set_effect_on_connect(False)
        if zone is None:
            for led in profile.led_ids:
                self._forget(f"lighting-{led}")
            colors = {led: effect["primary"] for led in profile.led_ids} if effect["kind"] == "static" else {}
            self._set(lighting=effect, zone_colors=colors)
        else:
            key = f"lighting-{zone}"
            colors = self.state.zone_colors or {led: effect["primary"] for led in profile.led_ids}
            self._set(lighting=self.state.lighting if self.state.zone_colors else effect, zone_colors={**colors, zone: effect["primary"]})
        self._schedule(key, SETTING_MS, lambda: mouse.set_lighting(zone=zone, **effect))

    def set_button(self, slot, binding):
        binding = binding.normalized()
        self._set(buttons={**self.state.buttons, slot: binding})
        mouse = self.mouse
        self._schedule(f"button-{slot}", 0, lambda: mouse.set_button(slot, binding))
        self._emit("buttons")

    # -- profiles stored on the mouse

    def _change_onboard(self, busy, change):
        """Run change(mouse), then show the settings of the profile in use."""
        self._flush()
        mouse = self.mouse
        self._emit("busy", busy)

        def finished(_):
            self._emit("busy", None)
            self.reload()

        def failed(error):
            self._emit("busy", None)
            self._write_failed(error)

        self._run(lambda: change(mouse), finished, failed)

    def activate_onboard(self, number):
        """Switch to another profile stored on the mouse and show its settings."""
        if number != self.state.onboard_active:
            self._change_onboard(None, lambda mouse: mouse.activate_onboard(number))

    def create_onboard(self, name):
        """Copy the profile in use to a free slot on the mouse and switch to the copy."""
        self._change_onboard("Creating the profile…", lambda mouse: mouse.activate_onboard(mouse.create_onboard(name)))

    def rename_onboard(self, number, name):
        if name != self.state.onboard_names.get(number):
            self._change_onboard("Renaming the profile…", lambda mouse: mouse.rename_onboard(number, name))

    def delete_onboard(self, number):
        self._change_onboard("Deleting the profile…", lambda mouse: mouse.delete_onboard(number))

    # -- animated lighting, which plays while the app runs

    @property
    def effect(self):
        """The effect chosen for this device, playing or not."""
        return self.animator.effect(self.device) or effect_from_json(self.prefs.get("effect"), self.device.profile)

    @property
    def effect_running(self):
        return self.animator.effect(self.device) is not None

    @property
    def effect_on_connect(self):
        return self.prefs.get("effect_on_connect") is True

    def battery_source(self, device):
        """The device whose battery a meter shows: itself, or for a dock the first mouse on USB.
        Mice on Bluetooth allow one connection only, which belongs to the window."""
        return next((d for d in [device, *self.devices] if d.profile and d.profile.power and not d.profile.bluetooth), None)

    def _play(self, device, effect):
        def find_battery():
            source = self.battery_source(device)
            return source and self._open_mouse(source)

        mouse = self._open_mouse(device)
        mouse.product_id = device.product_id
        self.animator.start(device, mouse, effect, find_battery)

    def start_effect(self):
        self._drop_lighting()
        self._play(self.device, self.effect)

    def stop_effect(self):
        self.animator.stop(self.device)

    def _drop_lighting(self):
        """Send a stored lighting change that is still waiting before frames cover it."""
        for key in [k for k in self._pending if k.startswith("lighting")]:
            self._cancel(self._pending[key][0])
            self._send(key)

    def set_effect(self, preset=None, **changes):
        """Change the effect. If it is playing, the change shows at once."""
        effect = (Effect.of(preset) if preset else self.effect).changed(**changes)
        self.prefs["effect"] = effect.as_json()
        self._save_soon()
        if self.effect_running:
            self.animator.start(self.device, None, effect)

    def set_effect_on_connect(self, on):
        if on != self.effect_on_connect:
            self.prefs["effect_on_connect"] = on
            self._save_soon()

    def _save_soon(self):
        """At most one write to disk while a slider moves."""
        if self._saving is None:
            def save():
                self._saving = None
                self._save()
            self._saving = self._later(500, save)

    def _follow_effects(self, before):
        """Start effects on devices that just appeared, and forget the ones that are gone."""
        for device in before:
            effect = self.animator.effect(device)
            if device not in self.devices and effect:
                self.animator.stop(device, restore=False)
                self._interrupted[device.profile.settings_key] = effect
        for device in self.devices:
            if device in before or not device.profile or not device.profile.frame_lights:
                continue
            key = device.profile.settings_key
            # The same mouse can appear a second time, when its cable is plugged in next to its receiver.
            twin = next((self.animator.effect(d) for d in self.animator.devices if d.profile.settings_key == key), None)
            effect = self._interrupted.pop(key, None) or twin
            if effect is None and self.store.device(key).get("effect_on_connect") is True:
                effect = effect_from_json(self.store.device(key).get("effect"), device.profile)
            if effect:
                self._play(device, effect)

    def _animation_changed(self, device, error):
        if error:
            self._emit("error", error)
        if device == self.device:
            self._emit("effect")

    # -- saved profiles

    @property
    def saved_profiles(self):
        return self.prefs.setdefault("profiles", {})

    def save_profile(self, name):
        self.saved_profiles[name] = snapshot(self.state)
        self._save()

    def delete_profile(self, name):
        self.saved_profiles.pop(name, None)
        self._save()

    def set_on_connect(self, value):
        self.prefs["on_connect"] = value
        self.prefs["last"] = snapshot(self.state)
        self._save()

    def apply_snapshot(self, saved, lighting=True):
        """Send only the settings that differ from what the mouse has now."""
        state = self.state
        saved = checked_snapshot(saved, self.mouse.profile)
        if not lighting:
            saved.pop("lighting", None)
            saved.pop("zone_colors", None)
        if "stages" in saved and state.stages:
            pairs, active = tuple(saved["stages"]), saved["active"]
            if pairs != state.stages.pairs:
                self._stages_changed(Stages.of(active, pairs, state.stages.ids))
                self.stage_memory[:len(pairs)] = pairs
            elif active != state.stages.active:
                self.select_stage(active)
        for name in SETTINGS:
            if name in saved and getattr(state, name) not in (None, saved[name]):
                self.set_value(name, saved[name])
        zones = saved.get("zone_colors")
        if zones:
            for led, color in zones.items():
                if color != state.zone_colors.get(led):
                    self.set_lighting(zone=led, kind="static", primary=color)
        elif "lighting" in saved and (saved["lighting"] != state.lighting or len(set(state.zone_colors.values())) > 1):
            self.set_lighting(**{"primary": (0, 255, 0), **saved["lighting"]} if saved["lighting"]["kind"] == "static" else saved["lighting"])
        for slot, binding in saved["buttons"].items():
            if slot in state.raw_buttons and binding != state.buttons.get(slot):
                self.set_button(slot, binding)
        self._emit("state")
