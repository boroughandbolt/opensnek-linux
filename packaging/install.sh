#!/bin/sh
# Installs OpenSnek for the current user and adds it to the application menu. No administrator rights needed.
set -eu
source=$(dirname "$(dirname "$(readlink -f "$0")")")
data=${XDG_DATA_HOME:-$HOME/.local/share}
target=$data/opensnek
# Checked before anything is copied, so a computer that cannot run this version keeps what it has.
command -v python3 >/dev/null || { echo "OpenSnek needs Python 3.11 or newer. Nothing was installed." >&2; exit 1; }
python3 "$source/opensnek/requirements.py" --notes || { printf '\nNothing was installed.\n' >&2; exit 1; }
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
