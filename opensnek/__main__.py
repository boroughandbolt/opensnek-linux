import argparse
import logging
import sys

from . import __version__, keys


def print_status():
    """Read-only: asks each device for its settings and prints them."""
    from . import bluez, transport
    from .bindings import KINDS
    from .bluetooth import BluetoothMouse
    from .device import Mouse

    devices = transport.discover() + bluez.discover()
    if not devices:
        print("No Razer device with a settings interface was found.")
        return 1
    result = 0
    for device in devices:
        wired = device.connection == "USB"
        print(f"{device.name} ({device.product_id:04X}) on {device.connection}{f' at {device.control_path}' if wired else ''}")
        profile = device.profile
        if profile is None:
            print("  Not supported.")
            continue
        link = transport.HidrawTransport(device.control_path) if wired else bluez.BluetoothLink(device)
        try:
            s = (Mouse if wired else BluetoothMouse)(profile, link).read_state()
        except transport.OpenSnekError as error:
            print(f"  {error}")
            result = 1
            continue
        finally:
            link.close()
        rows = [("Firmware", s.firmware), ("Battery", s.battery is not None and f"{s.battery}%{' (charging)' if s.charging else ''}")]
        if s.stages:
            names = [str(x) if x == y else f"{x}x{y}" for x, y in s.stages.pairs]
            rows += [("DPI", s.dpi), ("DPI stages", ", ".join(f"[{n}]" if i == s.stages.active else n for i, n in enumerate(names)))]
        rows += [("Polling rate", s.poll_rate and f"{s.poll_rate} Hz"), ("Sleep timeout", s.sleep_timeout and f"{s.sleep_timeout} s"),
                 ("Low battery", s.low_battery_raw and f"raw {s.low_battery_raw}"), ("Brightness", s.brightness), ("Lighting", s.lighting),
                 ("Wheel mode", {0: "Tactile", 1: "Free Spin"}.get(s.scroll_mode)), ("Onboard profile", s.onboard_active)]
        for name, value in rows:
            if value is not None and value is not False:
                print(f"  {name:<15} {value}")
        for button in profile.buttons:
            binding, raw = s.buttons.get(button.slot), s.raw_buttons.get(button.slot)
            action = "not reported" if raw is None else "custom" if binding is None else KINDS[binding.kind][0]
            if binding and binding.kind == "keyboard_simple":
                action = keys.describe(binding.hid_key, binding.modifiers)
            print(f"  {button.name:<22} {action:<18} {raw.hex(' ') if raw else ''}")
    return result


def run():
    parser = argparse.ArgumentParser(prog="opensnek", description="Configure Razer devices on Linux.")
    parser.add_argument("--status", action="store_true", help="print the settings of connected devices without changing anything")
    parser.add_argument("--demo", action="store_true", help="open the app with pretend devices")
    parser.add_argument("--background", action="store_true", help="start in the tray without opening the window")
    parser.add_argument("--version", action="version", version=__version__)
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
    if args.status:
        return print_status()
    from .ui.app import main
    return main(args.demo, args.background)


if __name__ == "__main__":
    sys.exit(run())
