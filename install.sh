#!/bin/sh
# Crea el entorno y agrega "DMSS Linux" al menú de aplicaciones.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
# Dependencias del sistema (Debian/Ubuntu): sudo apt install python3-pyqt6 python3-venv
[ -d "$DIR/.venv" ] || python3 -m venv --system-site-packages "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"
mkdir -p "$HOME/.local/share/applications"
cat > "$HOME/.local/share/applications/dmss-linux.desktop" <<DESK
[Desktop Entry]
Type=Application
Name=DMSS Linux
Comment=Ver cámaras y NVR Dahua en vivo
Exec=$DIR/dmss-linux
Icon=camera-video
Categories=AudioVideo;Video;Network;
DESK
echo "Listo. Buscá 'DMSS Linux' en el menú o ejecutá $DIR/dmss-linux"
