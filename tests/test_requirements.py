"""Who may install: computers that meet the requirements, whatever their distribution is called."""

import ast
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from opensnek import requirements as r

ROOT = Path(__file__).parent.parent
SYSTEMS = {  # name: (os-release, family, known to be too old)
    "Arch Linux ARM": ("ID=archarm\nID_LIKE=arch", "arch", False),
    "Manjaro": ("ID=manjaro\nID_LIKE=arch", "arch", False),
    "Debian 12": ('ID=debian\nVERSION_ID="12"\nVERSION_CODENAME=bookworm', "debian", True),
    "Debian 13": ('ID=debian\nVERSION_ID="13"\nVERSION_CODENAME=trixie', "debian", False),
    "Debian testing": ("ID=debian\nVERSION_CODENAME=forky", "debian", False),
    "Ubuntu 22.04": ('ID=ubuntu\nID_LIKE=debian\nVERSION_ID="22.04"\nVERSION_CODENAME=jammy\nUBUNTU_CODENAME=jammy', "ubuntu", True),
    "Ubuntu 24.04": ('ID=ubuntu\nID_LIKE=debian\nVERSION_ID="24.04"\nVERSION_CODENAME=noble\nUBUNTU_CODENAME=noble', "ubuntu", False),
    "Ubuntu 26.04": ('ID=ubuntu\nID_LIKE=debian\nVERSION_ID="26.04"\nVERSION_CODENAME=resolute\nUBUNTU_CODENAME=resolute', "ubuntu", False),
    "Linux Mint 22": ('ID=linuxmint\nID_LIKE="ubuntu debian"\nVERSION_ID="22"\nVERSION_CODENAME=wilma\nUBUNTU_CODENAME=noble', "ubuntu", False),
    "LMDE 7": ('ID=linuxmint\nID_LIKE=debian\nVERSION_ID="7"\nVERSION_CODENAME=gigi\nDEBIAN_CODENAME=trixie', "debian", False),
    "Fedora 39": ("ID=fedora\nVERSION_ID=39\nPLATFORM_ID=platform:f39", "fedora", True),
    "Fedora 40": ("ID=fedora\nVERSION_ID=40\nPLATFORM_ID=platform:f40", "fedora", False),
    "Rocky Linux 9": ('ID=rocky\nID_LIKE="rhel centos fedora"\nVERSION_ID="9.6"\nPLATFORM_ID="platform:el9"', "fedora", True),
    "Rocky Linux 10": ('ID=rocky\nID_LIKE="rhel centos fedora"\nVERSION_ID="10.0"\nPLATFORM_ID="platform:el10"', "fedora", False),
    "openSUSE Leap 15.6": ('ID="opensuse-leap"\nID_LIKE="suse opensuse"\nVERSION_ID="15.6"', "suse", True),
    "openSUSE Leap 16.0": ('ID="opensuse-leap"\nID_LIKE="suse opensuse"\nVERSION_ID="16.0"', "suse", False),
    "openSUSE Tumbleweed": ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\nVERSION_ID="20261220"', "suse", False),
    "Alpine 3.19": ("ID=alpine\nVERSION_ID=3.19.9", "alpine", True),
    "Alpine 3.20": ("ID=alpine\nVERSION_ID=3.20.0", "alpine", False),
    "Something Else": ("ID=else", None, False),
}


def system(name):
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder, "os-release")
        path.write_text(f'PRETTY_NAME="{name}"\n# comment\n{SYSTEMS[name][0]}\n')
        return r.read_os_release([str(Path(folder, "none")), str(path)])


def pretend_gi(folder, version=(1, 5), svg=True, adw=True, gtk=True):
    """A stand-in for PyGObject that reports the wanted versions."""
    package = Path(folder, "gi")
    package.mkdir()
    (package / "__init__.py").write_text(f"""
def require_version(name, version):
    if (name == "Adw" and not {adw}) or (name == "Gtk" and not {gtk}):
        raise ValueError("Namespace not available")
""")
    (package / "repository.py").write_text(f"""
class Adw:
    get_major_version, get_minor_version = (lambda: {version[0]}), (lambda: {version[1]})
class GLib:
    class Error(Exception): pass
class GdkPixbuf:
    class PixbufLoader:
        def write(self, data):
            if not {svg}: raise GLib.Error("Unrecognized image file format")
        def close(self): pass
        def get_pixbuf(self): return self
""")


class RequirementsTests(unittest.TestCase):
    def test_distributions(self):
        for name, (_, family, too_old) in SYSTEMS.items():
            with self.subTest(name):
                self.assertEqual((r.family(system(name)), r.is_too_old(system(name))), (family, too_old))

    def test_advice(self):
        missing = [("libadwaita is missing.", False)]
        for name, (_, family, too_old) in SYSTEMS.items():
            with self.subTest(name):
                text = r.explain(missing, system(name))
                if too_old:  # installing packages would not help, so it is not suggested
                    self.assertIn(f"{name} is not supported", text)
                    self.assertNotIn("sudo", text)
                elif family:
                    self.assertIn(r.FAMILIES[family][0], text)
        self.assertIn("Ubuntu 24.04", r.explain(missing, system("Ubuntu 22.04")))
        self.assertIn("works is 10", r.explain(missing, system("Rocky Linux 9")))
        self.assertIn("Update Debian 13", r.explain([("old", True)], system("Debian 13")))

    def test_damaged_or_absent_os_release(self):
        self.assertEqual(r.read_os_release(["/nonexistent"]), {})
        for system_ in ({}, {"ID": "", "VERSION_ID": "x.y"}, {"ID": "fedora", "VERSION_ID": ""}):
            self.assertFalse(r.is_too_old(system_))
            self.assertIn("cannot run", r.explain([("x", False)], system_))

    def test_readable_by_old_python(self):
        ast.parse(Path(r.__file__).read_text(), feature_version=(3, 6))
        with mock.patch.object(sys, "version_info", (3, 10, 4)):
            text, newer = r.find_problems()[0]
        self.assertTrue(newer and "This is 3.10" in text, text)

    def install(self, **versions):
        """Run the real installer in a pretend home that already holds an older copy."""
        with tempfile.TemporaryDirectory() as folder:
            pretend_gi(folder, **versions)
            home = Path(folder, "home")
            old = home / ".local/share/opensnek/opensnek/old.py"
            old.parent.mkdir(parents=True)
            old.touch()
            env = {**os.environ, "HOME": str(home), "XDG_DATA_HOME": str(home / ".local/share"), "PYTHONPATH": folder, "PYTHONDONTWRITEBYTECODE": "1"}
            done = subprocess.run([ROOT / "packaging/install.sh"], env=env, capture_output=True, text=True)
            return done.returncode, done.stderr, old.exists(), sum(1 for f in home.rglob("*") if f.is_file())

    def test_installs_where_it_can_run(self):
        code, error, old_left, files = self.install(version=(1, 5))
        self.assertEqual((code, error, old_left), (0, "", False))
        self.assertGreater(files, 20)

    def test_refuses_and_touches_nothing_elsewhere(self):
        for problem, versions in {"This is 1.4": {"version": (1, 4)}, "This is 0.9": {"version": (0, 9)}, "SVG": {"svg": False},
                                  "libadwaita is missing": {"adw": False}, "GTK 4 is missing": {"gtk": False}}.items():
            with self.subTest(problem):
                code, error, old_left, files = self.install(**versions)
                self.assertEqual((code, old_left, files), (1, True, 1))
                self.assertIn(problem, error)
                self.assertIn("Nothing was installed", error)


if __name__ == "__main__":
    unittest.main()
