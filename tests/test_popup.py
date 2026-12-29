import unittest

from gi.repository import GLib

from opensnek.device import Stages
from opensnek.ui.popup import Popup, describe


class FakeBus:
    """Answers at once. `missing` are the names nobody owns."""

    def __init__(self, missing=()):
        self.missing, self.calls = missing, []

    def call(self, name, _path, _interface, method, arguments, _reply, _flags, _timeout, _cancellable, done):
        self.calls.append((method, arguments.unpack()))
        done(self, name)

    def call_finish(self, name):
        if name in self.missing:
            raise GLib.Error("nobody there")
        return GLib.Variant("(u)", (7,))


class PopupTests(unittest.TestCase):
    def test_text(self):
        self.assertEqual(describe(Stages(2, (400, 800, 1200), (1, 2, 3))), "1,200 DPI · Stage 3")
        self.assertEqual(describe(Stages.of(0, [(1600, 800), (400, 400)], (1, 2))), "1,600 × 800 DPI · Stage 1")

    def test_kde(self):
        bus = FakeBus()
        Popup(bus).show("800 DPI")
        self.assertEqual(bus.calls, [("showText", ("input-mouse", "800 DPI"))])

    def test_other_desktops_get_one_notification_that_changes(self):
        bus = FakeBus(["org.kde.plasmashell"])
        popup = Popup(bus)
        popup.show("800 DPI")
        popup.show("1,200 DPI")
        sent = [arguments for method, arguments in bus.calls if method == "Notify"]
        self.assertEqual([(a[1], a[3]) for a in sent], [(0, "800 DPI"), (7, "1,200 DPI")])

    def test_neither(self):
        Popup(FakeBus(["org.kde.plasmashell", "org.freedesktop.Notifications"])).show("800 DPI")


if __name__ == "__main__":
    unittest.main()
