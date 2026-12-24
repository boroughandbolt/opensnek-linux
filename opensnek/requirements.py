"""Checks whether this computer can run OpenSnek. Run by packaging/install.sh and opensnek.sh.

It goes by what is installed, not by the distribution's name; the name only picks the advice.
Keep this file readable by old Python versions, or they show a syntax error instead of the message.
"""

import os
import sys

if __name__ == "__main__":  # load nothing from the folder this file is in
    sys.path[:] = [p for p in sys.path if os.path.realpath(p) != os.path.dirname(os.path.realpath(__file__))]

PYTHON = (3, 11)
ADWAITA = (1, 7)  # Adw.ToggleGroup; brings a new enough GTK with it

# family: (command that installs the packages, first release that is new enough)
FAMILIES = {
    "arch": ("sudo pacman -S --needed gtk4 libadwaita python-gobject librsvg", ""),
    "fedora": ("sudo dnf install gtk4 libadwaita python3-gobject librsvg2", "Fedora 42"),
    "debian": ("sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common", "Debian 13"),
    "ubuntu": ("sudo apt install python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common", "Ubuntu 25.04"),
    "suse": ("sudo zypper install python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1", "openSUSE Leap 16 or Tumbleweed"),
    "alpine": ("doas apk add python3 py3-gobject3 gtk4.0 libadwaita librsvg", "Alpine 3.22"),
    "void": ("sudo xbps-install python3-gobject gtk4 libadwaita librsvg", ""),
}
OLD_CODENAMES = {"focal", "jammy", "noble", "oracular", "buster", "bullseye", "bookworm"}  # Ubuntu, Debian and what is built on them
OLD_RELEASES = {"fedora": (42,), "alpine": (3, 22), "opensuse-leap": (16,)}  # the first that is not too old
SVG = b'<svg xmlns="http://www.w3.org/2000/svg" width="4" height="4"><path d="M0 0h4v4H0z"/></svg>'


def numbers(text):
    """"3.22.1" -> (3, 22, 1)"""
    found = []
    for part in text.split("."):
        if not part.isdigit():
            break
        found.append(int(part))
    return tuple(found)


def read_os_release(paths=("/etc/os-release", "/usr/lib/os-release")):
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as file:
                lines = file.read().splitlines()
        except OSError:
            continue
        pairs = [line.split("=", 1) for line in lines if "=" in line and not line.startswith("#")]
        return {key.strip(): value.strip().strip("\"'") for key, value in pairs}
    return {}


def family(system):
    """The key in FAMILIES of this distribution or the one it is built on, or None."""
    for name in [system.get("ID", "")] + system.get("ID_LIKE", "").split():
        name = {"archarm": "arch", "opensuse": "suse", "sles": "suse"}.get(name, "suse" if name.startswith("opensuse-") else name)
        if name in FAMILIES:
            return name
    return None


def is_too_old(system):
    """True for releases known to ship a libadwaita that is too old, so that installing packages cannot help."""
    if OLD_CODENAMES & {system.get(key) for key in ("VERSION_CODENAME", "UBUNTU_CODENAME", "DEBIAN_CODENAME")}:
        return True
    if system.get("PLATFORM_ID", "") in ("platform:el8", "platform:el9", "platform:el10"):
        return True
    version = numbers(system.get("VERSION_ID", ""))
    return bool(version) and version < OLD_RELEASES.get(system.get("ID"), ())


def find_problems():
    """[(text, True if a newer version is needed rather than a missing package)]"""
    if sys.version_info[:2] < PYTHON:
        return [("Python %d.%d or newer is needed. This is %d.%d (%s)." % (PYTHON + tuple(sys.version_info[:2]) + (sys.executable,)), True)]
    try:
        import gi
    except ImportError:
        return [("PyGObject is missing for the Python at %s." % sys.executable, False)]
    try:
        gi.require_version("Gtk", "4.0")
    except ValueError:
        return [("GTK 4 is missing.", False)]
    try:
        gi.require_version("Adw", "1")
        from gi.repository import Adw
    except (ImportError, ValueError):
        return [("libadwaita is missing.", False)]
    version = (Adw.get_major_version(), Adw.get_minor_version())
    if version < ADWAITA:
        return [("libadwaita %d.%d or newer is needed. This is %d.%d." % (ADWAITA + version), True)]
    return [] if can_draw_svg() else [("Support for SVG pictures (librsvg) is missing.", False)]


def can_draw_svg():
    try:
        import gi
        gi.require_version("GdkPixbuf", "2.0")
        from gi.repository import GdkPixbuf, GLib
    except (ImportError, ValueError):
        return False
    loader = GdkPixbuf.PixbufLoader()
    try:
        loader.write(SVG)
        loader.close()
        return loader.get_pixbuf() is not None
    except GLib.Error:
        try:
            loader.close()  # GdkPixbuf warns about loaders left open
        except GLib.Error:
            pass
        return False


def explain(problems, system):
    """The message for someone whose computer does not meet the requirements."""
    name = system.get("PRETTY_NAME") or "This system"
    command, first = FAMILIES.get(family(system), ("", ""))
    too_old = is_too_old(system)
    lines = ["OpenSnek cannot run on this computer%s." % (" yet" if not too_old and not any(newer for _, newer in problems) else ""), ""]
    lines += ["  " + text for text, _ in problems] + [""]
    if too_old:
        lines.append("%s is not supported: its libadwaita is older than %d.%d." % ((name,) + ADWAITA))
        if system.get("PLATFORM_ID", "").startswith("platform:el"):
            lines.append("No release of it is new enough so far.")
        elif first:
            lines.append("The first release that works is %s, or a system built on it." % first)
    elif any(newer for _, newer in problems):
        lines.append("Update %s and try again. If that does not help, this release is too old for OpenSnek." % name)
    elif command:
        lines += ["Install what is missing, then try again:", "", "  " + command]
    else:
        lines.append("Install Python 3.11 or newer, libadwaita 1.7 or newer, GTK 4, PyGObject and librsvg, then try again.")
    return "\n".join(lines)


def notes():
    """Things that limit OpenSnek without stopping it."""
    if not os.path.isdir("/run/systemd/seats"):
        return ["Note: neither systemd-logind nor elogind is running here. Without one, the permission rule for USB devices has no effect. Bluetooth is not affected."]
    return []


def main():
    problems = find_problems()
    if problems:
        sys.stderr.write(explain(problems, read_os_release()) + "\n")
        return 1
    if "--notes" in sys.argv[1:]:
        sys.stdout.write("".join(note + "\n" for note in notes()))
    return 0


if __name__ == "__main__":
    sys.exit(main())
