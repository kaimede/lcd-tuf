#!/usr/bin/env bash
# Desinstala el servicio systemd y el acceso desde el menu.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Este script necesita root: sudo $0" >&2
    exit 1
fi

systemctl disable --now lcd-tuf.service || true
rm -f /etc/systemd/system/lcd-tuf.service
systemctl daemon-reload
rm -f "$HOME/.local/share/applications/lcd-tuf.desktop"
echo "Servicio desinstalado."
