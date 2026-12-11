#!/usr/bin/env bash
# Instala lcd-tuf como servicio systemd y crea el acceso desde el menu.
#
# El script no asume ninguna distro concreta: usa las rutas estandar de
# systemd (/etc/systemd/system, ~/.local/share/applications) y detecto el
# interprete de Python y el usuario destino.
#
#   sudo ./scripts/install.sh [--udev]
#
# --udev  Ademas instala la regla udev para poder usar el dispositivo sin
#         root (el servicio sigue usando root, asi que es opcional).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT=/etc/systemd/system/lcd-tuf.service
UDEV_RULE=/etc/udev/rules.d/70-lcd-tuf.rules
INSTALL_UDEV=0

for arg in "$@"; do
    case "$arg" in
        --udev) INSTALL_UDEV=1 ;;
        -h|--help)
            sed -n '2,11p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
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

if ! command -v systemctl >/dev/null 2>&1; then
    echo "Este sistema no usa systemd: instala el servicio a mano o usa" >&2
    echo "  ./lcd-tuf daemon en primer plano." >&2
    exit 1
fi

# ----------------------------------------------------------------------
# Usuario destino
# ----------------------------------------------------------------------
# Con sudo se conserva HOME, pero con pkexec HOME pasa a ser /root.
# Resolvemos el home del usuario que lanzo el script.
RUN_USER="${SUDO_USER:-}"
if [[ -z "$RUN_USER" && -n "${PKEXEC_UID:-}" ]]; then
    RUN_USER="$(getent passwd "$PKEXEC_UID" | cut -d: -f1)"
fi
if [[ -z "$RUN_USER" ]]; then
    RUN_USER="$(logname 2>/dev/null || true)"
fi
if [[ -z "$RUN_USER" || "$RUN_USER" == "root" ]]; then
    echo "No se pudo saber que usuario usa el servicio." >&2
    echo "Ejecuta el script con sudo desde la sesion de ese usuario." >&2
    exit 1
fi
TARGET_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6)"
if [[ -z "$TARGET_HOME" ]]; then
    echo "No se pudo localizar el home de $RUN_USER" >&2
    exit 1
fi

# ----------------------------------------------------------------------
# Python
# ----------------------------------------------------------------------
PYTHON_BIN="$(command -v python3 || true)"
if [[ -z "$PYTHON_BIN" ]]; then
    echo "No se encontro python3 en el PATH: instala Python 3.11 o superior." >&2
    exit 1
fi
if ! "$PYTHON_BIN" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
    echo "$PYTHON_BIN es anterior a Python 3.11 (hace falta tomllib)." >&2
    exit 1
fi

# ----------------------------------------------------------------------
# Dependencias: se avisa, no se instala nada sin permiso
# ----------------------------------------------------------------------
deps_missing=0
check_python_module() {
    if ! "$PYTHON_BIN" -c "import $1" >/dev/null 2>&1; then
        deps_missing=1
        echo "  FALTA  $2"
    else
        echo "  OK     $2"
    fi
}

echo "Comprobando dependencias (no se instala nada):"
check_python_module PIL "Pillow (dashboard y conversion)"
check_python_module tomlkit "tomlkit (opcional, conserva comentarios)"
check_python_module gi "PyGObject (solo para la GUI)"
if command -v ffmpeg >/dev/null 2>&1; then
    echo "  OK     ffmpeg"
else
    deps_missing=1
    echo "  FALTA  ffmpeg (Pillow hace de respaldo)"
fi

if [[ $deps_missing -ne 0 ]]; then
    . /etc/os-release 2>/dev/null || true
    echo
    echo "Faltan dependencias. Segun la distro:"
    case "${ID:-}" in
        arch|cachyos|manjaro)
            echo "  sudo pacman -S --needed python-pillow python-tomlkit python-gobject gtk4 libadwaita ffmpeg" ;;
        debian|ubuntu)
            echo "  sudo apt install python3-pil python3-tomlkit python3-gi gir1.2-gtk-4.0 gir1.2-adw-1 ffmpeg" ;;
        fedora)
            echo "  sudo dnf install python3-pillow python3-tomlkit python3-gobject gtk4 libadwaita ffmpeg" ;;
        opensuse*)
            echo "  sudo zypper install python3-Pillow python3-tomlkit python3-gobject gtk4 libadwaita ffmpeg" ;;
        *)
            echo "  (instala Pillow, tomlkit, PyGObject, GTK4, libadwaita y ffmpeg con tu gestor de paquetes)" ;;
    esac
    echo
    echo "El servicio puede arrancar igualmente: solo la GUI y el dashboard"
    echo "necesitan Pillow, y la conversion de imagenes tiene a ffmpeg como respaldo."
fi

# ----------------------------------------------------------------------
# Configuracion para esta maquina
# ----------------------------------------------------------------------
# `init` solo rellena lo que falte (por ejemplo, si la imagen por defecto
# no existe). No escribe el usuario en el TOML: el daemon lo deduce del
# propietario del fichero, y asi el repositorio sigue siendo portable.
echo "Preparando la configuracion"
PYTHONPATH="$REPO" "$PYTHON_BIN" -m lcdtuf --config "$REPO/config.toml" init || true

# ----------------------------------------------------------------------
# Unidad systemd
# ----------------------------------------------------------------------
echo "Instalando el servicio systemd en $UNIT"
sed -e "s|__REPO__|$REPO|g" -e "s|__PYTHON__|$PYTHON_BIN|g" \
    "$REPO/systemd/lcd-tuf.service" > "$UNIT"
chmod 644 "$UNIT"

systemctl daemon-reload
# enable + restart (no enable --now): si el servicio ya estaba corriendo se
# reinicia, para que cargue el codigo nuevo.
systemctl enable lcd-tuf.service
systemctl restart lcd-tuf.service

# ----------------------------------------------------------------------
# Comando en el PATH del usuario
# ----------------------------------------------------------------------
BIN_DIR="$TARGET_HOME/.local/bin"
mkdir -p "$BIN_DIR"
WRAPPER="$BIN_DIR/lcd-tuf"

# Si ya hay un enlace simbolico al lanzador del repositorio se respeta (es la
# forma recomendada de usarlo). OJO: hay que borrar el destino antes de
# escribir, o la redireccion seguiria el enlace y machacaria el lanzador del
# repositorio.
use_symlink=0
if [[ -L "$WRAPPER" ]]; then
    actual="$(readlink -f "$WRAPPER" 2>/dev/null || true)"
    if [[ "$actual" == "$REPO/lcd-tuf" ]]; then
        use_symlink=1
    fi
fi
rm -f "$WRAPPER"
if [[ $use_symlink -eq 1 ]]; then
    ln -s "$REPO/lcd-tuf" "$WRAPPER"
    echo "El comando $WRAPPER apunta al lanzador del repositorio"
else
    cat > "$WRAPPER" <<'WRAPPER_EOF'
#!/usr/bin/env bash
# Generado por scripts/install.sh: lanza lcd-tuf con el interprete detectado.
cd "__REPO__" || exit 1
exec "__PYTHON__" -m lcdtuf "$@"
WRAPPER_EOF
    sed -i -e "s|__REPO__|$REPO|g" -e "s|__PYTHON__|$PYTHON_BIN|g" "$WRAPPER"
    chmod 755 "$WRAPPER"
fi

# ----------------------------------------------------------------------
# Acceso desde el menu
# ----------------------------------------------------------------------
mkdir -p "$TARGET_HOME/.local/share/applications"
DESKTOP="$TARGET_HOME/.local/share/applications/lcd-tuf.desktop"
rm -f "$DESKTOP"
sed -e "s|__REPO__|$REPO|g" -e "s|__BIN__|$BIN_DIR|g" \
    "$REPO/scripts/lcd-tuf.desktop" > "$DESKTOP"
chmod 755 "$DESKTOP"

# ----------------------------------------------------------------------
# Icono
# ----------------------------------------------------------------------
# Se instala en el tema de iconos del sistema (raiz) y en el del usuario,
# para que el lanzador lo encuentre en cualquier sesion.
install_icon() {
    local destino="$1"
    mkdir -p "$destino/hicolor/scalable/apps" "$destino/hicolor/128x128/apps"
    install -m 644 "$REPO/assets/lcd-tuf.svg" "$destino/hicolor/scalable/apps/lcd-tuf.svg"
    install -m 644 "$REPO/assets/lcd-tuf.png" "$destino/hicolor/128x128/apps/lcd-tuf.png"
}
install_icon /usr/share/icons
install_icon "$TARGET_HOME/.local/share/icons"
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
    gtk-update-icon-cache -f -t "$TARGET_HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$TARGET_HOME/.local/share/applications" >/dev/null 2>&1 || true
fi
echo "Icono instalado (lcd-tuf)"

# ----------------------------------------------------------------------
# Regla udev (opcional)
# ----------------------------------------------------------------------
if [[ $INSTALL_UDEV -eq 1 ]]; then
    echo 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1c7b", TAG+="uaccess"' \
        > "$UDEV_RULE"
    chmod 644 "$UDEV_RULE"
    udevadm control --reload-rules
    udevadm trigger
    echo "Regla udev instalada en $UDEV_RULE"
fi

echo
echo "Listo. Comandos utiles:"
echo "  systemctl status lcd-tuf"
echo "  systemctl restart lcd-tuf"
echo "  $BIN_DIR/lcd-tuf status"
echo "  $BIN_DIR/lcd-tuf gui"
echo "  $BIN_DIR/lcd-tuf doctor"

# El PATH que importa es el del usuario, no el de root (que es el que tiene
# sudo). Se consulta con su shell de login.
USER_PATH="$(su -s /bin/sh -c 'echo $PATH' "$RUN_USER" 2>/dev/null || true)"
case ":${USER_PATH:-$PATH}:" in
    *":$BIN_DIR:"*) ;;
    *) echo
       echo "Aviso: $BIN_DIR no esta en el PATH de $RUN_USER. Anadelo con:"
       echo "  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.bashrc"
       echo "  (y recarga la shell: exec \$SHELL)" ;;
esac
