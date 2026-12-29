# OpenSnek for Linux

An unofficial Linux port of [OpenSnek](https://github.com/gh123man/OpenSnek), the macOS app for configuring Razer mice without Synapse. All credit for the original app and the protocol work goes to gh123man and the OpenSnek contributors. It keeps OpenSnek's layout and features and replaces the macOS parts with Linux ones. No kernel module or background driver is needed.

![The OpenSnek window](screenshot.png)

## Run it

Download `opensnek-linux-….tar.gz` from the [releases page](https://github.com/boroughandbolt/opensnek-linux/releases), extract it, and in the extracted folder run:

```
./opensnek.sh            open the app
./opensnek.sh --demo     open it with pretend devices, one of each model
./opensnek.sh --status   print the settings of connected devices, changing nothing
```

`packaging/install.sh` adds it to your application menu, for your user only.

To update, download the newest `opensnek-linux-….tar.gz` from the [releases page](https://github.com/boroughandbolt/opensnek-linux/releases), extract it and run its `packaging/install.sh`. Then quit OpenSnek from its tray icon and open it again. Your settings are kept. `sha256sum -c SHA256SUMS` checks that a download arrived undamaged.

## Requirements

Python 3.11 or newer, libadwaita 1.5 or newer, GTK 4, PyGObject and librsvg. The installer checks these first. If something is missing it names the packages to install, and if your distribution is too old it says so. Either way it then changes nothing.

| Distribution | New enough | Too old | Packages |
|---|---|---|---|
| Arch and based on it | yes | | `gtk4 libadwaita python-gobject librsvg` |
| Fedora | 40 and newer | 39 and older | `gtk4 libadwaita python3-gobject librsvg2` |
| Debian | 13 and newer | 12 and older | `python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 librsvg2-common` |
| Ubuntu | 24.04 and newer, Linux Mint 22 | 23.10 and older | as Debian |
| openSUSE | Tumbleweed, Leap 16 | Leap 15 | `python3-gobject typelib-1_0-Gtk-4_0 typelib-1_0-Adw-1` |
| Alpine | 3.20 and newer | 3.19 and older | `py3-gobject3 gtk4.0 libadwaita librsvg` |
| RHEL, Rocky, AlmaLinux, CentOS Stream | 10 | 9 and older | as Fedora |

"New enough" means the distribution has the right versions, not that OpenSnek has been tried on it. USB devices also need systemd-logind or elogind, which nearly every desktop has.

## Tested on

A Razer Basilisk V3 X HyperSpeed, on two 64-bit ARM (aarch64) systems with KDE Plasma on Wayland:

- Arch Linux ARM, on its USB receiver.
- SteamOS 0.4.5, over Bluetooth. Reading its settings, switching between DPI stages and the pop-up for the DPI button were tried, nothing else yet. This mouse does not report its buttons over Bluetooth, so they show as "Not reported".

That is the only device tried on real hardware so far. Every other model is ported from OpenSnek's source and tested only against simulated devices. Other Linux distributions, desktops and Intel/AMD computers have not been tried yet; reports are welcome.

## Supported devices

| Device | USB cable or receiver | Bluetooth |
|---|---|---|
| Basilisk V3 X HyperSpeed | yes | yes |
| Basilisk V3 | yes | |
| Basilisk V3 Pro | yes | yes |
| Basilisk V3 35K | yes | |
| Basilisk V3 Pro 35K Phantom Green Edition | yes | yes |
| Basilisk V4 HyperSpeed | yes | yes |
| Basilisk Mobile | yes | yes |
| Orochi V2 | | yes |
| Naga Pro, Naga V2 Pro, Naga V2 HyperSpeed, Naga V3 Pro | yes | yes |
| Basilisk, Lancehead Tournament Edition | DPI, polling rate and lighting | |
| Huntsman Mini, Tartarus Pro, Mouse Dock, Mouse Dock Pro | lighting | |

This is the same list as OpenSnek, and each device offers the settings OpenSnek offers for it: DPI stages (with separate horizontal and vertical DPI), polling rate, sleep timeout, low battery threshold, wheel modes, onboard lighting per zone, button remapping with shortcuts, turbo and DPI clutch, profiles stored on the mouse, and animated "Advanced" lighting.

What differs from OpenSnek:

- Changes go to the stored profile in use. The others can be switched to, renamed and deleted, not edited in the background. A new one starts as a copy of the one in use. OpenSnek asks before deleting one.
- "Restore Last Profile" applies when a device is shown in the window. With several devices connected, the others get it when you select them.
- Pressing the DPI button on the mouse shows the new DPI on the screen for a moment: with KDE's own pop-up, or a notification on other desktops. It works while OpenSnek runs in the tray, and Settings turns it off.
- There is no built-in updater, because the app never goes online. New versions are GitHub releases.

Creating, renaming and deleting stored profiles, and Advanced lighting, have **not been tried on a real mouse yet**, because the mouse this was tested on has neither.

Advanced lighting is drawn by the app, so it plays only while OpenSnek is running. It stops while the screen is locked and uses more battery on a wireless mouse. It works over USB on the Basilisk V3, V3 Pro and V3 35K, the Naga V2 Pro and the Mouse Dock.

Over Bluetooth a mouse offers fewer settings than on USB, as in OpenSnek. The Basilisk V3 Pro 35K forgets changes made over Bluetooth when it is switched off.

## Permission

**USB.** Linux reserves a device's settings channel for administrators. The app shows the one command that installs `packaging/70-opensnek.rules`, which opens it to the person logged in at the computer, for the models above only. It opens one settings channel per model (two on the Basilisk V4 HyperSpeed and Naga V3 Pro, where the right one is not confirmed) and, on some Basilisk mice, the channel that reports the DPI button.

What that means for security: any program running under your login can then use those channels too, not just OpenSnek. Such a program could change the device's settings, including making a mouse button type keys, and on some mice could read the mouse's own movement and clicks. The channels that carry typing on the Huntsman Mini and Tartarus Pro stay closed. Programs you run already have wide access to your account, so this adds a little to what a malicious one could do rather than opening a way in.

To undo the rule, delete `/etc/udev/rules.d/70-opensnek.rules` and reconnect the device.

**Bluetooth.** No rule is needed. Pair the mouse in your desktop's Bluetooth settings first. OpenSnek asks the system's Bluetooth service which Razer mice are connected and uses only their settings service. It never scans, pairs or connects by itself. To show a new DPI at once it also listens to the mouse's input, which includes movement and clicks, and drops everything but the DPI announcements. SteamOS allows that. Many distributions do not; there the pop-up only comes while OpenSnek's window is open, up to two seconds late.

OpenSnek never runs as administrator, contains no internet code, and reads keys only while you are recording a shortcut in its window.

## Your data

Settings live in `~/.config/opensnek`. The first time OpenSnek reads a mouse it saves the buttons as they were to `original-buttons-<model>.json`, and never overwrites that file. It cannot do that for a mouse that does not report its buttons over Bluetooth, so connect such a mouse by USB once before changing its buttons.

## Development

`requirements.py` is the check the installer runs.

`python3 -m unittest discover -s tests -t .` runs the tests against simulated devices and a stand-in for the Bluetooth service. Expected values marked "upstream" come from OpenSnek's own tests.

`protocol.py`, `profiles.py`, `bindings.py`, `device.py` and `bluetooth.py` are ported from OpenSnek's Swift source; `onboard.py` and `effects.py` hold stored profiles and Advanced lighting, which `animation.py` plays; `transport.py` talks to Linux hidraw and `bluez.py` to the Bluetooth service; `controller.py` links them to the window in `ui/`. After changing the device table, run `packaging/make_rules.py`. `packaging/release.sh` runs the tests and builds the files for a GitHub release in `dist/`.

## Licence

Apache License 2.0, as OpenSnek. The protocol work, design, mouse drawings and app icon are by gh123man and the OpenSnek contributors, from commit `9fc182b`, rewritten in Python and modified for Linux. Not affiliated with Razer.
