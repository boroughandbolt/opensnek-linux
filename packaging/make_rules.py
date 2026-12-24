"""Writes 70-opensnek.rules from the device table. Run it after changing opensnek/profiles.py."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from opensnek.profiles import ALL_PROFILES  # noqa: E402

lines = ["# Lets the person logged in at this computer change settings on supported Razer devices with OpenSnek.",
         "# Only the channels OpenSnek uses are opened: the one that carries settings and, on some mice, in01,",
         "# which reports the DPI button. Bluetooth mice need no rule. Made by packaging/make_rules.py."]
for profile in ALL_PROFILES:
    if not profile.bluetooth:
        lines.append(f"# {profile.name}")
        for product in profile.product_ids:
            for number in sorted({*profile.control_interfaces, *((1,) if profile.dpi_events else ())}):
                lines.append(f'KERNEL=="hidraw*", SUBSYSTEM=="hidraw", ATTRS{{modalias}}=="usb:v1532p{product:04X}*in{number:02d}", TAG+="uaccess"')
Path(__file__).with_name("70-opensnek.rules").write_text("\n".join(lines) + "\n")
