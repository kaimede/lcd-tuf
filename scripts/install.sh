#!/usr/bin/env bash
# Instala el servicio systemd (system, como root) y el acceso desde el menu.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT=/etc/systemd/system/lcd-tuf.service

if [[ $EUID -ne 0 ]]; then
    echo "Este script necesita root: sudo $0" >&2
    exit 1
fi

echo "Instalando el servicio systemd en $UNIT"
sed -e "s|__REPO__|$REPO|g" "$REPO/systemd/lcd-tuf.service" > "$UNIT"

systemctl daemon-reload
systemctl enable --now lcd-tuf.service

mkdir -p "$HOME/.local/share/applications"
sed -e "s|__REPO__|$REPO|g" "$REPO/scripts/lcd-tuf.desktop" \
    > "$HOME/.local/share/applications/lcd-tuf.desktop"
chmod +x "$HOME/.local/share/applications/lcd-tuf.desktop"

echo
echo "Listo. Comandos utiles:"
echo "  systemctl status lcd-tuf"
echo "  systemctl restart lcd-tuf"
echo "  $REPO/lcd-tuf status"
echo "  $REPO/lcd-tuf gui"
