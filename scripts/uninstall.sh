#!/usr/bin/env bash
# Desinstala el servicio systemd y el acceso desde el menu.
#
#   sudo ./scripts/uninstall.sh [--udev]
#
# --udev  Tambien borra la regla udev que instala install.sh --udev.
set -euo pipefail

UNIT="${LCD_TUF_UNIT:-/etc/systemd/system/lcd-tuf.service}"
UDEV_RULE="${LCD_TUF_UDEV_RULE:-/etc/udev/rules.d/70-lcd-tuf.rules}"
# El codigo instalado por install.sh (propiedad de root).
LIBDIR="${LCD_TUF_LIBDIR:-/usr/lib/lcd-tuf}"
# El grupo del dispositivo y su declaracion en sysusers.
SERVICE_GROUP=lcd-tuf
SYSUSERS_FILE=/usr/lib/sysusers.d/lcd-tuf.conf
REMOVE_UDEV=0

for arg in "$@"; do
    case "$arg" in
        --udev) REMOVE_UDEV=1 ;;
        -h|--help)
            sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Opcion desconocida: $arg (usa --help)" >&2
            exit 2
            ;;
    esac
done

if [[ $EUID -ne 0 ]]; then
    echo "Este script necesita root: sudo $0" >&2
    exit 1
fi

RUN_USER="${SUDO_USER:-}"
if [[ -z "$RUN_USER" && -n "${PKEXEC_UID:-}" ]]; then
    RUN_USER="$(getent passwd "$PKEXEC_UID" | cut -d: -f1)"
fi
if [[ -z "$RUN_USER" ]]; then
    RUN_USER="$(logname 2>/dev/null || true)"
fi
TARGET_HOME="$HOME"
if [[ -n "$RUN_USER" ]]; then
    TARGET_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
fi

systemctl disable --now lcd-tuf.service || true
rm -f "$UNIT"
systemctl daemon-reload
# El codigo instalado en la ruta de root tambien se borra: si se queda,
# es codigo de root que ya no sirve para nada.
if [[ -d "$LIBDIR" ]]; then
    rm -rf "$LIBDIR"
    echo "Codigo instalado eliminado: $LIBDIR"
fi
# El grupo del dispositivo tambien se va: si se queda, es un grupo del
# sistema que ya no usa nadie.
rm -f "$SYSUSERS_FILE"
if getent group "$SERVICE_GROUP" >/dev/null 2>&1; then
    groupdel "$SERVICE_GROUP" 2>/dev/null \
        && echo "Grupo eliminado: $SERVICE_GROUP" || true
fi
rm -f "$TARGET_HOME/.local/share/applications/lcd-tuf.desktop"
rm -f "$TARGET_HOME/.local/bin/lcd-tuf"
rm -f /usr/share/icons/hicolor/scalable/apps/lcd-tuf.svg
rm -f /usr/share/icons/hicolor/128x128/apps/lcd-tuf.png
rm -f "$TARGET_HOME/.local/share/icons/hicolor/scalable/apps/lcd-tuf.svg"
rm -f "$TARGET_HOME/.local/share/icons/hicolor/128x128/apps/lcd-tuf.png"
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi

if [[ $REMOVE_UDEV -eq 1 && -f "$UDEV_RULE" ]]; then
    rm -f "$UDEV_RULE"
    udevadm control --reload-rules || true
    udevadm trigger || true
    echo "Regla udev eliminada."
fi

echo "Servicio desinstalado."
echo "El repositorio y config.toml se quedan: no se borra nada del proyecto."
