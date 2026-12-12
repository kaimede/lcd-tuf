#!/usr/bin/env bash
# Instala lcd-tuf como servicio systemd y crea el acceso desde el menu.
#
# El script no asume ninguna distro concreta: usa las rutas estandar de
# systemd (/etc/systemd/system, ~/.local/share/applications) y detecto el
# interprete de Python y el usuario destino.
#
#   sudo ./scripts/install.sh [--root] [--udev] [--dry-run] [--rebind-helper]
#
# Por defecto el servicio corre como el usuario que instala (sin root): el
# dispositivo se abre con una regla udev que lo da a un grupo dedicado.
#
# --root           El servicio corre como root (el modo antiguo). Util si el
#                  grupo o la regla udev no funcionan en tu maquina.
# --udev           Ademas instala la regla udev para que la CLI y la GUI
#                  puedan tocar el dispositivo (en el modo usuario ya se
#                  instala, porque sin ella el daemon no abre el panel).
# --dry-run        Muestra lo que se haria y no escribe nada. No necesita root.
# --rebind-helper  Instala el helper de root que re-ata el USB al reanudar.
#                  Solo si lo necesitas: primero comprueba si el kernel ya
#                  lo hace (el daemon lo avisa en el journal).
#
# El codigo del servicio se instala en una ruta de root (LCD_TUF_LIBDIR, por
# defecto /usr/lib/lcd-tuf) y la configuracion sigue en el home del usuario
# (LCD_TUF_CONFIG, por defecto el config.toml del repositorio).
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
UNIT="${LCD_TUF_UNIT:-/etc/systemd/system/lcd-tuf.service}"
UDEV_RULE="${LCD_TUF_UDEV_RULE:-/etc/udev/rules.d/70-lcd-tuf.rules}"
LIBDIR="${LCD_TUF_LIBDIR:-/usr/lib/lcd-tuf}"
CONFIG="${LCD_TUF_CONFIG:-$REPO/config.toml}"
INSTALL_UDEV=0
DRY_RUN=0
SERVICE_MODE=usuario
REBIND_HELPER=0
# Grupo con acceso al dispositivo HID. El servicio lo recibe como grupo
# suplementario, asi que el usuario no tiene que pertenecer a el.
SERVICE_GROUP=lcd-tuf
SYSUSERS_FILE=/usr/lib/sysusers.d/lcd-tuf.conf
SLEEP_HELPER=/usr/lib/systemd/system-sleep/50-lcd-tuf-rebind

for arg in "$@"; do
    case "$arg" in
        --udev) INSTALL_UDEV=1 ;;
        --dry-run) DRY_RUN=1 ;;
        --root) SERVICE_MODE=root ;;
        --rebind-helper) REBIND_HELPER=1 ;;
        -h|--help)
            sed -n '2,32p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
            exit 0
            ;;
        *)
            echo "Opcion desconocida: $arg (usa --help)" >&2
            exit 2
            ;;
    esac
done

# El modo dry-run no escribe nada, asi que no necesita root.
if [[ $DRY_RUN -eq 0 && $EUID -ne 0 ]]; then
    echo "Este script necesita root: sudo $0" >&2
    exit 1
fi

if [[ $DRY_RUN -eq 0 ]] && ! command -v systemctl >/dev/null 2>&1; then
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
    if [[ $DRY_RUN -eq 1 ]]; then
        RUN_USER="$(id -un)"
    else
        echo "No se pudo saber que usuario usa el servicio." >&2
        echo "Ejecuta el script con sudo desde la sesion de ese usuario." >&2
        exit 1
    fi
fi
TARGET_HOME="$(getent passwd "$RUN_USER" | cut -d: -f6 || true)"
if [[ -z "$TARGET_HOME" ]]; then
    if [[ $DRY_RUN -eq 1 ]]; then
        TARGET_HOME="$HOME"
    else
        echo "No se pudo localizar el home de $RUN_USER" >&2
        exit 1
    fi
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

if [[ $DRY_RUN -eq 0 ]]; then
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
# Rutas de la instalacion
# ----------------------------------------------------------------------
BIN_DIR="$TARGET_HOME/.local/bin"
WRAPPER="$BIN_DIR/lcd-tuf"
DESKTOP_DIR="$TARGET_HOME/.local/share/applications"
DESKTOP="$DESKTOP_DIR/lcd-tuf.desktop"

# Plantilla del comando del usuario. Se renderiza con render-template.py
# (igual que la unidad y el .desktop) para que una ruta con & o | no rompa
# el fichero generado.
WRAPPER_TEMPLATE_TEXT="$(cat <<'WRAPPER_EOF'
#!/usr/bin/env bash
# Generado por scripts/install.sh: lanza el codigo instalado en __LIBDIR__.
# El codigo es de root; la configuracion sigue en el home del usuario.
export PYTHONPATH="__LIBDIR__"
exec "__PYTHON__" -m lcdtuf --config "__CONFIG__" "$@"
WRAPPER_EOF
)"

# ----------------------------------------------------------------------
# Renderizado de plantillas
# ----------------------------------------------------------------------
# El repositorio es escribible por el usuario, asi que NINGUN fichero de
# el se ejecuta como root: el renderizado se hace siempre como el usuario
# del servicio y root solo copia el resultado a su destino.
#
# run_as_user ORDEN...
run_as_user() {
    if command -v runuser >/dev/null 2>&1; then
        runuser -u "$RUN_USER" -- "$@"
        return
    fi
    local linea=""
    for par in "$@"; do
        linea="$linea $(printf '%q' "$par")"
    done
    su -s /bin/sh -c "$linea" "$RUN_USER"
}

# render_plantilla PLANTILLA DESTINO CLAVE=VALOR ...
# El destino "-" escribe el resultado en la salida estandar.
render_plantilla() {
    local plantilla="$1" destino="$2"
    shift 2
    local argumentos=("$plantilla" "$destino")
    for par in "$@"; do
        argumentos+=("$par")
    done
    "$PYTHON_BIN" "$REPO/scripts/render-template.py" "${argumentos[@]}"
}

# render_plantilla_como_usuario PLANTILLA DESTINO CLAVE=VALOR ...
render_plantilla_como_usuario() {
    local plantilla="$1" destino="$2"
    shift 2
    local argumentos=("$plantilla" "$destino")
    for par in "$@"; do
        argumentos+=("$par")
    done
    run_as_user "$PYTHON_BIN" "$REPO/scripts/render-template.py" \
        "${argumentos[@]}"
}

# ----------------------------------------------------------------------
# Valores de la unidad segun el modo
# ----------------------------------------------------------------------
# En modo usuario el servicio corre como el usuario que instala y recibe el
# grupo del dispositivo como grupo suplementario: asi el daemon abre el
# panel sin ser root y sin meter al usuario en el grupo a mano.
if [[ "$SERVICE_MODE" == "root" ]]; then
    USER_DIRECTIVES=""
    RUNTIME_DIR_MODE="0755"
else
    USER_DIRECTIVES="User=$RUN_USER
SupplementaryGroups=$SERVICE_GROUP"
    RUNTIME_DIR_MODE="0700"
fi

# ----------------------------------------------------------------------
# Modo dry-run: se enseña lo que se haria y no se escribe nada
# ----------------------------------------------------------------------
if [[ $DRY_RUN -eq 1 ]]; then
    echo "== Dry-run: no se escribe nada =="
    echo
    echo "-- Rutas --"
    echo "  Codigo instalado:  $LIBDIR"
    echo "  Configuracion:     $CONFIG"
    echo "  Unidad systemd:    $UNIT"
    echo "  Comando:           $WRAPPER"
    echo "  Lanzador de menu:  $DESKTOP"
    echo "  Regla udev:        $UDEV_RULE"
    echo "  Usuario destino:   $RUN_USER"
    echo "  Modo del servicio: $SERVICE_MODE"
    echo "  Grupo del panel:   $SERVICE_GROUP"
    echo
    echo "-- Unidad systemd --"
    render_plantilla "$REPO/systemd/lcd-tuf.service" - \
        LIBDIR="$LIBDIR" PYTHON="$PYTHON_BIN" CONFIG="$CONFIG" \
        USER_DIRECTIVES="$USER_DIRECTIVES" \
        RUNTIME_DIR_MODE="$RUNTIME_DIR_MODE"
    echo
    echo "-- Comando $WRAPPER --"
    printf '%s\n' "$WRAPPER_TEMPLATE_TEXT" \
        | render_plantilla - - LIBDIR="$LIBDIR" PYTHON="$PYTHON_BIN" \
              CONFIG="$CONFIG"
    echo
    echo "-- Lanzador de menu --"
    render_plantilla "$REPO/scripts/lcd-tuf.desktop" - BIN="$BIN_DIR"
    exit 0
fi

# ----------------------------------------------------------------------
# Configuracion para esta maquina
# ----------------------------------------------------------------------
# `init` solo rellena lo que falte (por ejemplo, si la imagen por defecto
# no existe). No escribe el usuario en el TOML: el daemon lo deduce del
# propietario del fichero, y asi el repositorio sigue siendo portable.
# OJO: el codigo del repositorio no se ejecuta como root, sino como el
# usuario del servicio.
echo "Preparando la configuracion como $RUN_USER"
run_as_user env "PYTHONPATH=$REPO" "$PYTHON_BIN" -m lcdtuf \
    --config "$CONFIG" init || true

# ----------------------------------------------------------------------
# Codigo instalado (propiedad de root)
# ----------------------------------------------------------------------
# El servicio corre como root (necesita /dev/hidraw*), asi que el codigo no
# puede vivir en un directorio que pueda escribir un usuario: si no, escribir
# un .py ahi es ejecucion de codigo como root en el siguiente reinicio.
echo "Instalando el codigo en $LIBDIR"
TMP_RENDER="$(run_as_user mktemp -d)"
trap 'rm -rf "$TMP_RENDER"' EXIT
install -d -m 755 -o root -g root "$LIBDIR"
install -d -m 755 -o root -g root "$LIBDIR/lcdtuf"
install -m 644 -o root -g root "$REPO"/lcdtuf/*.py "$LIBDIR/lcdtuf/"

# ----------------------------------------------------------------------
# Grupo y regla udev: acceso al panel sin root
# ----------------------------------------------------------------------
# El grupo lo crea systemd-sysusers (idempotente). El servicio lo recibe
# como grupo suplementario, de modo que el usuario no tiene que pertenecer
# a el ni cerrar sesion.
if [[ "$SERVICE_MODE" != "root" || $INSTALL_UDEV -eq 1 ]]; then
    echo "Preparando el grupo $SERVICE_GROUP y la regla udev"
    install -d -m 755 "$(dirname "$SYSUSERS_FILE")"
    printf 'g %s -\n' "$SERVICE_GROUP" > "$SYSUSERS_FILE"
    chmod 644 "$SYSUSERS_FILE"
    if command -v systemd-sysusers >/dev/null 2>&1; then
        systemd-sysusers "$SYSUSERS_FILE" || true
    fi
    if ! getent group "$SERVICE_GROUP" >/dev/null 2>&1; then
        groupadd --system "$SERVICE_GROUP" || true
    fi
    printf 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1c7b", MODE="0660", GROUP="%s", TAG+="uaccess"\n' \
        "$SERVICE_GROUP" > "$UDEV_RULE"
    chmod 644 "$UDEV_RULE"
    udevadm control --reload-rules || true
    udevadm trigger || true
    echo "Regla udev instalada en $UDEV_RULE"
fi

# ----------------------------------------------------------------------
# Helper de reanudar (opcional)
# ----------------------------------------------------------------------
# El re-atar el USB escribe en /sys: solo root puede. Si el kernel sigue
# desatando las interfaces al suspender, este helper lo resuelve al
# reanudar, como root y durante unos milisegundos.
if [[ $REBIND_HELPER -eq 1 ]]; then
    echo "Instalando el helper de reanudar en $SLEEP_HELPER"
    install -d -m 755 "$(dirname "$SLEEP_HELPER")"
    printf '%s\n' "$(cat "$REPO/scripts/system-sleep-rebind.sh")" \
        > "$TMP_RENDER/rebind.sh"
    render_plantilla_como_usuario "$TMP_RENDER/rebind.sh" \
        "$TMP_RENDER/rebind-final.sh" LIBDIR="$LIBDIR" PYTHON="$PYTHON_BIN"
    install -m 755 "$TMP_RENDER/rebind-final.sh" "$SLEEP_HELPER"
fi

# ----------------------------------------------------------------------
# Unidad systemd
# ----------------------------------------------------------------------
echo "Instalando el servicio systemd en $UNIT"
render_plantilla_como_usuario "$REPO/systemd/lcd-tuf.service" \
    "$TMP_RENDER/lcd-tuf.service" \
    LIBDIR="$LIBDIR" PYTHON="$PYTHON_BIN" CONFIG="$CONFIG" \
    USER_DIRECTIVES="$USER_DIRECTIVES" \
    RUNTIME_DIR_MODE="$RUNTIME_DIR_MODE"
install -m 644 -o root -g root "$TMP_RENDER/lcd-tuf.service" "$UNIT"

systemctl daemon-reload
# enable + restart (no enable --now): si el servicio ya estaba corriendo se
# reinicia, para que cargue el codigo nuevo.
systemctl enable lcd-tuf.service
systemctl restart lcd-tuf.service

# El daemon puede morir nada mas arrancar (un TOML invalido, el
# dispositivo que no esta): sin esta comprobacion, la instalacion
# reportaria "Listo" con el servicio caido.
servicio_activo=0
for _ in 1 2 3 4 5 6 7 8 9 10; do
    if systemctl is-active --quiet lcd-tuf.service; then
        servicio_activo=1
        break
    fi
    sleep 1
done
if [[ $servicio_activo -eq 0 ]]; then
    echo "El servicio lcd-tuf no ha quedado activo. Ultimas lineas del journal:" >&2
    journalctl -u lcd-tuf.service -n 20 --no-pager >&2 || true
    exit 1
fi

# ----------------------------------------------------------------------
# Comando en el PATH del usuario
# ----------------------------------------------------------------------
mkdir -p "$BIN_DIR"

# OJO: hay que borrar el destino antes de escribir, o la redireccion
# seguiria un enlace simbolico y machacaria el lanzador del repositorio.
rm -f "$WRAPPER"
printf '%s\n' "$WRAPPER_TEMPLATE_TEXT" > "$TMP_RENDER/wrapper.txt"
chmod 644 "$TMP_RENDER/wrapper.txt"
render_plantilla_como_usuario "$TMP_RENDER/wrapper.txt" \
    "$TMP_RENDER/wrapper" \
    LIBDIR="$LIBDIR" PYTHON="$PYTHON_BIN" CONFIG="$CONFIG"
install -m 755 "$TMP_RENDER/wrapper" "$WRAPPER"

# ----------------------------------------------------------------------
# Acceso desde el menu
# ----------------------------------------------------------------------
mkdir -p "$DESKTOP_DIR"
rm -f "$DESKTOP"
render_plantilla_como_usuario "$REPO/scripts/lcd-tuf.desktop" \
    "$TMP_RENDER/lcd-tuf.desktop" BIN="$BIN_DIR"
install -m 755 "$TMP_RENDER/lcd-tuf.desktop" "$DESKTOP"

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
