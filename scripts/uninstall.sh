#!/usr/bin/env bash
# Desinstala el servicio systemd y el acceso desde el menu.
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Este script necesita root: sudo $0" >&2
    exit 1
fi

RUN_USER="${SUDO_USER:-}"
if [[ -z "$RUN_USER" && -n "${PKEXEC_UID:-}" ]]; then
    RUN_USER="$(getent passwd "$PKEXEC_UID" | cut -d: -f1)"
fi
TARGET_HOME="$HOME"
if [[ -n "$RUN_USER" ]]; then
    TARGET_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
fi

systemctl disable --now lcd-tuf.service || true
rm -f /etc/systemd/system/lcd-tuf.service
systemctl daemon-reload
rm -f "$TARGET_HOME/.local/share/applications/lcd-tuf.desktop"
echo "Servicio desinstalado."
