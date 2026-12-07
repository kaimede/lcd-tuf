#!/usr/bin/env bash
# Instala el servicio systemd (system, como root) y el acceso desde el menu.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT=/etc/systemd/system/lcd-tuf.service

if [[ $EUID -ne 0 ]]; then
    echo "Este script necesita root: sudo $0" >&2
    exit 1
fi

# Con sudo se conserva HOME, pero con pkexec HOME pasa a ser /root.
# Resolvemos el home del usuario que lanzo el script.
RUN_USER="${SUDO_USER:-}"
if [[ -z "$RUN_USER" && -n "${PKEXEC_UID:-}" ]]; then
    RUN_USER="$(getent passwd "$PKEXEC_UID" | cut -d: -f1)"
fi
TARGET_HOME="$HOME"
if [[ -n "$RUN_USER" ]]; then
    TARGET_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
fi

echo "Instalando el servicio systemd en $UNIT"
echo "Acceso desde el menu para el usuario ${RUN_USER:-$(id -un)} ($TARGET_HOME)"
sed -e "s|__REPO__|$REPO|g" "$REPO/systemd/lcd-tuf.service" > "$UNIT"

systemctl daemon-reload
systemctl enable --now lcd-tuf.service

mkdir -p "$TARGET_HOME/.local/share/applications"
sed -e "s|__REPO__|$REPO|g" "$REPO/scripts/lcd-tuf.desktop" \
    > "$TARGET_HOME/.local/share/applications/lcd-tuf.desktop"
chmod +x "$TARGET_HOME/.local/share/applications/lcd-tuf.desktop"

echo
echo "Listo. Comandos utiles:"
echo "  systemctl status lcd-tuf"
echo "  systemctl restart lcd-tuf"
echo "  $REPO/lcd-tuf status"
echo "  $REPO/lcd-tuf gui"
