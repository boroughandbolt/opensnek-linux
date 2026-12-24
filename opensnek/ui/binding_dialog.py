"""The "Edit binding" sheet."""

from dataclasses import replace

from gi.repository import Adw, Gdk, Gtk

from .. import keys
from ..bindings import KINDS, Binding, available_kinds, presses_to_turbo, turbo_to_presses
from .widgets import box, button, clear, dropdown, label, mouse_icon, spacer, switch, wrapped

GDK_MODIFIERS = [(Gdk.ModifierType.CONTROL_MASK, 0x01), (Gdk.ModifierType.SHIFT_MASK, 0x02),
                 (Gdk.ModifierType.ALT_MASK, 0x04), (Gdk.ModifierType.SUPER_MASK, 0x08)]


class BindingDialog(Adw.Dialog):
    def __init__(self, slot, binding, profile, on_save):
        super().__init__(title="Edit binding", content_width=400)
        self.slot, self.profile, self.on_save = slot, profile, on_save
        self.draft = binding
        self.recording = False
        self.options = box(True, 14)
        # An action set by other software shows as Custom and is only replaced when the user picks another.
        kinds = [(kind, f"{info[1]}  ·  {info[0]}") for kind, info in KINDS.items() if kind in available_kinds(slot.slot, profile)]
        if binding is None:
            kinds.insert(0, (None, "Keep as it is now"))
        self.save = button("Save binding", self._save, "suggested-action")
        header = box(False, 10, [mouse_icon(slot.icon, 32), box(True, 2, [label(slot.name, "card-title"), label(f"{slot.group} · Edit binding", "hint")])])
        picker = dropdown(kinds, binding.kind if binding else None, self._kind_changed)
        picker.set_hexpand(True)
        footer = box(False, 8, [spacer(), button("Cancel", self.close), self.save])
        self.set_child(box(True, 18, [header, self._row("Action", picker), self.options, footer],
                           margin_top=20, margin_bottom=16, margin_start=20, margin_end=20))
        controller = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", self._key_pressed)
        controller.connect("key-released", self._key_released)
        self.add_controller(controller)
        self._show_options()

    @staticmethod
    def _row(title, control):
        return box(False, 14, [label(title, "secondary", width_request=68), control])

    def _kind_changed(self, kind):
        if kind is None:
            self.draft = None
        elif self.draft is None:
            self.draft = Binding(kind)
        else:
            self.draft = replace(self.draft, kind=kind)
        self.recording = False
        self._show_options()

    def _show_options(self):
        clear(self.options)
        draft = self.draft
        self.save.set_sensitive(draft is not None)
        if draft is None:
            return
        if draft.kind == "keyboard_simple":
            self.record = button("", self._toggle_recording, "soft")
            self._show_shortcut()
            self.options.append(self._row("Shortcut", self.record))
            key = dropdown(keys.KEY_OPTIONS, draft.hid_key, lambda value: self._set_key(hid_key=value))
            key.set_enable_search(True)
            key.set_expression(Gtk.PropertyExpression.new(Gtk.StringObject, None, "string"))
            key.set_search_match_mode(Gtk.StringFilterMatchMode.SUBSTRING)
            key.set_hexpand(True)
            self.options.append(self._row("Key", key))
            modifiers = box(False, 6)
            for bit, name in keys.MODIFIERS[:4]:
                toggle = Gtk.ToggleButton(label=name, active=bool(draft.modifiers & bit), css_classes=["soft"])
                toggle.connect("toggled", lambda t, b=bit: self._set_key(modifiers=(self.draft.modifiers | b) if t.get_active() else (self.draft.modifiers & ~b)))
                modifiers.append(toggle)
            self.options.append(self._row("Hold", modifiers))
        if draft.supports_turbo:
            controls = box(False, 12, [switch(draft.turbo, self._turbo_changed)])
            if draft.turbo:
                rate = Gtk.SpinButton.new_with_range(1, 20, 1)
                rate.set_value(turbo_to_presses(draft.turbo_rate))
                rate.connect("value-changed", lambda s: self._set(turbo_rate=presses_to_turbo(s.get_value_as_int())))
                controls.append(rate)
                controls.append(label("presses/sec", "secondary"))
            self.options.append(self._row("Turbo", controls))
        if draft.kind == "dpi_clutch":
            dpi = Gtk.SpinButton.new_with_range(100, self.profile.max_dpi, 50)
            dpi.set_value(draft.clutch_dpi)
            dpi.connect("value-changed", lambda s: self._set(clutch_dpi=s.get_value_as_int()))
            self.options.append(self._row("DPI", box(False, 12, [dpi, label("while held down", "secondary")])))
        if self.slot.slot in (1, 2) and draft.kind not in ("default", {1: "left_click", 2: "right_click"}[self.slot.slot]):
            self.options.append(wrapped(f"This replaces {self.slot.name.lower()}. Make sure you have another way to click, such as a touchpad or a second mouse.", "hint", "low"))

    def _set(self, **changes):
        self.draft = replace(self.draft, **changes)

    def _set_key(self, **changes):
        self._set(**changes)
        self._show_shortcut()

    def _show_shortcut(self):
        self.record.set_label("Press a key…" if self.recording else keys.describe(self.draft.hid_key, self.draft.modifiers))
        self.record.set_tooltip_text("Click, then press the key or shortcut")

    def _turbo_changed(self, on):
        self._set(turbo=on)
        self._show_options()

    def _toggle_recording(self):
        self.recording = not self.recording
        self._show_shortcut()

    def _finish_recording(self, hid, state):
        self.recording = False
        self._set(hid_key=hid, modifiers=sum(bit for mask, bit in GDK_MODIFIERS if state & mask))
        self._show_options()

    def _key_pressed(self, _controller, _keyval, keycode, state):
        if not self.recording:
            return False
        hid = keys.hid_from_gtk_keycode(keycode)
        if hid is not None and not 224 <= hid <= 231:
            self._finish_recording(hid, state)
        return True

    def _key_released(self, _controller, _keyval, keycode, state):
        hid = keys.hid_from_gtk_keycode(keycode)
        if self.recording and hid is not None and 224 <= hid <= 231:  # a modifier on its own
            own = next((mask for mask, bit in GDK_MODIFIERS if bit in (1 << (hid - 224), 1 << max(0, hid - 228))), 0)
            self._finish_recording(hid, state & ~own)

    def _save(self):
        self.on_save(self.draft.normalized())
        self.close()
