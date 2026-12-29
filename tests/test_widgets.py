import unittest

try:
    import gi
    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw, Gtk
    if DISPLAY := Gtk.init_check():
        Adw.init()
        from opensnek.ui import widgets
except (ImportError, ValueError):
    DISPLAY = False


@unittest.skipUnless(DISPLAY, "needs a display")
class LinkedButtonTests(unittest.TestCase):
    """The stand-in for the toggle group of libadwaita 1.7."""

    def make(self, options, active):
        self.calls = []
        row = widgets._linked_buttons(options, active, self.calls.append)
        self.buttons = [row.get_first_child()]
        while following := self.buttons[-1].get_next_sibling():
            self.buttons.append(following)

    def pressed(self):
        return [b.get_label() for b in self.buttons if b.get_active()]

    def test_reports_only_what_the_user_changes(self):
        self.make([(125, "125 Hz"), (500, "500 Hz"), (1000, "1,000 Hz")], 500)
        self.assertEqual((self.pressed(), self.calls), (["500 Hz"], []))
        self.buttons[2].emit("clicked")
        self.assertEqual((self.pressed(), self.calls), (["1,000 Hz"], [1000]))
        self.buttons[2].emit("clicked")  # the pressed one stays pressed
        self.assertEqual((self.pressed(), self.calls), (["1,000 Hz"], [1000]))

    def test_unknown_value_presses_nothing(self):
        self.make([(False, "All"), (True, "Each")], None)
        self.assertEqual((self.pressed(), self.calls), ([], []))
        self.buttons[0].emit("clicked")
        self.assertEqual(self.calls, [False])


if __name__ == "__main__":
    unittest.main()
