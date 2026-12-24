#!/bin/sh
# Installs OpenSnek for the current user and adds it to the application menu. No administrator rights needed.
set -eu
source=$(dirname "$(dirname "$(readlink -f "$0")")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
target=$data/opensnek
python3 -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); from gi.repository import Adw' || {
    echo "OpenSnek needs GTK 4, libadwaita and PyGObject. On Arch: sudo pacman -S gtk4 libadwaita python-gobject" >&2
    exit 1
}
mkdir -p "$target" "$HOME/.local/bin" "$data/applications" "$data/icons/hicolor/512x512/apps"
rm -rf "$target/opensnek" "$target/packaging"
cp -r "$source/opensnek" "$source/packaging" "$source/opensnek.sh" "$source/LICENSE" "$source/README.md" "$target/"
ln -sf "$target/opensnek.sh" "$HOME/.local/bin/opensnek"
cp "$source/opensnek/resources/opensnek.png" "$data/icons/hicolor/512x512/apps/io.github.opensnek.Linux.png"
launcher=$(printf %s "$target/opensnek.sh" | sed 's/[\\"`$]/\\&/g; s/%/%%/g; s/\\/\\\\/g')
cat > "$data/applications/io.github.opensnek.Linux.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=OpenSnek
Comment=Configure Razer mice and keyboards
Exec="$launcher"
Icon=io.github.opensnek.Linux
Terminal=false
Categories=Settings;HardwareSettings;
EOF
echo "Installed. Open OpenSnek from the application menu."
