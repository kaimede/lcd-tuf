"""Interfaz de linea de comandos de lcd-tuf."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import argparse
import copy
import json
import os
import signal
import sys
import threading
from pathlib import Path

from . import config as config_mod
from .client import ControlClient, DaemonUnavailable
from .daemon import run_daemon
from .engine import DisplayEngine

PACKAGE_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = PACKAGE_ROOT / "config.toml"

# Fuentes que se buscan cuando la configuracion no apunta a ninguna imagen.
DEFAULT_SOURCE_CANDIDATES = ("gamer.gif", "cyber-punk.gif", "screen.jpg")


def find_config(explicit: str | None = None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    env = os.environ.get("LCDF_TUF_CONFIG")
    if env:
        return Path(env).expanduser()
    local = Path.cwd() / "config.toml"
    if local.exists():
        return local
    if DEFAULT_CONFIG.exists():
        return DEFAULT_CONFIG
    return local


def _socket_for(config: dict, config_path: Path | None) -> str:
    daemon_cfg = config.get("daemon", {}) or {}
    return str(daemon_cfg.get("socket_path") or "/run/lcd-tuf/control.sock")


def _build_config(args, config_path: Path) -> dict:
    config = config_mod.load_config(config_path)
    display = config["display"]
    source = config["source"]
    device = config["device"]

    if getattr(args, "image", None):
        source["path"] = str(Path(args.image).expanduser().resolve())
    if getattr(args, "mode", None):
        display["mode"] = args.mode
    if getattr(args, "gif", False):
        display["mode"] = "gif"
    if getattr(args, "temps", False):
        display["mode"] = "temps"
    if getattr(args, "overlay", False):
        display["mode"] = "overlay"
    if getattr(args, "raw", False):
        display["raw"] = True
    if getattr(args, "rotate", None) is not None:
        source["rotate_degrees"] = args.rotate
    if getattr(args, "interval", None) is not None:
        display["interval_ms"] = int(args.interval * 1000)
    if getattr(args, "brightness", None) is not None:
        display["brightness"] = int(args.brightness)
    if getattr(args, "ack_timeout", None) is not None:
        config["refresh"]["ack_timeout_ms"] = int(args.ack_timeout * 1000)
    if getattr(args, "pid", None):
        device["product_id"] = args.pid
    return config


# ----------------------------------------------------------------------
# Subcomandos
# ----------------------------------------------------------------------
def cmd_show(args) -> int:
    config_path = find_config(args.config)
    config = _build_config(args, config_path)
    problems = config_mod.validate_config(config, config_path)
    if problems:
        for problem in problems:
            print(f"Error: {problem}", file=sys.stderr)
        return 2

    preview = config.get("daemon", {}).get("preview_path")
    engine = DisplayEngine(config, config_path,
                           preview_path=preview if args.preview else None)

    stop = threading.Event()

    def handle_signal(signum, frame):
        stop.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    if args.once:
        if not engine.connect():
            print(f"Error: {engine.last_error}", file=sys.stderr)
            return 1
        ok = engine.send_cycle()
        engine.close()
        if ok:
            print("Envio completado.")
            return 0
        print(f"Enviado sin confirmacion del dispositivo "
              f"({engine.last_error or 'sin ack'})", file=sys.stderr)
        return 0

    engine.run(stop)
    engine.close()
    print(f"Detenido tras {engine.frames_sent} envio(s).")
    return 0


def cmd_daemon(args) -> int:
    config_path = find_config(args.config)
    return run_daemon(config_path, args.socket)


def cmd_gui(args) -> int:
    from .gui import run_gui

    config_path = find_config(args.config)
    return run_gui(config_path)


def cmd_status(args) -> int:
    config_path = find_config(args.config)
    config = config_mod.load_config(config_path)
    socket_path = args.socket or _socket_for(config, config_path)
    try:
        client = ControlClient(socket_path)
        response = client.request({"cmd": "status"})
    except DaemonUnavailable as exc:
        print(f"El daemon no responde ({exc}).")
        print(f"  Socket esperado: {socket_path}")
        return 1
    status = response.get("status", {})
    if args.json:
        print(json.dumps(status, indent=2, ensure_ascii=False))
        return 0
    print(f"Estado:      {status.get('state')}")
    print(f"Modo:        {status.get('mode')}")
    print(f"Imagen:      {status.get('source')}")
    print(f"Init node:   {status.get('init_node')}")
    print(f"Bulk node:   {status.get('bulk_node')}")
    print(f"Envios:      {status.get('frames_sent')} ({status.get('cycles')} ciclos)")
    print(f"Ultimo ack:  {status.get('last_ack')}")
    print(f"Brillo:      {status.get('brightness')}%")
    print(f"Uptime:      {status.get('uptime_s')} s")
    if status.get("last_error"):
        print(f"Ultimo error: {status['last_error']}")
    temps = status.get("temps") or {}
    if temps:
        print("Temperaturas: " + ", ".join(f"{k}={v}C" for k, v in temps.items()))
    return 0


def cmd_stop(args) -> int:
    config_path = find_config(args.config)
    config = config_mod.load_config(config_path)
    socket_path = args.socket or _socket_for(config, config_path)
    try:
        response = ControlClient(socket_path).request({"cmd": "shutdown"})
    except DaemonUnavailable as exc:
        print(f"No se pudo contactar con el daemon: {exc}", file=sys.stderr)
        return 1
    print("Daemon detenido." if response.get("ok") else response.get("error"))
    return 0 if response.get("ok") else 1



def _portable_path(path: Path, base: Path) -> str:
    """Ruta relativa al directorio de la configuracion si se puede.

    Asi el TOML sigue siendo valido si el repositorio se mueve de sitio.
    """
    return config_mod.portable_path(path, base)



def _diff_keys(old: dict, new: dict, prefix: str = "") -> list[str]:
    """Claves cuyo valor ha cambiado, con su ruta (tabla.clave)."""
    changes: list[str] = []
    for key in sorted(set(old) | set(new)):
        before = old.get(key)
        after = new.get(key)
        if isinstance(before, dict) and isinstance(after, dict):
            changes.extend(_diff_keys(before, after, f"{prefix}{key}."))
        elif before != after:
            changes.append(f"{prefix}{key}")
    return changes



def cmd_init(args) -> int:
    """Prepara la configuracion para la maquina en la que se instala.

    No pisa lo que el usuario haya configurado a mano: solo rellena lo que
    falta, el usuario del socket de control y el fichero que se envia.
    """
    config_path = find_config(args.config)
    config = config_mod.load_config(config_path)
    original = copy.deepcopy(config)

    # El usuario solo se escribe si se pide a mano: si se deja vacio, el
    # daemon lo deduce del propietario de este fichero y el TOML sigue
    # siendo portable entre maquinas.
    user = str(args.user or "").strip()
    if user and not str(config["daemon"].get("control_user") or "").strip():
        config["daemon"]["control_user"] = user

    base = config_mod.resolve_basedir(config, config_path).resolve()
    source = None
    if args.source:
        source = Path(args.source).expanduser().resolve()
    else:
        current = config_mod.resolve_source_path(config, config_path)
        if current.exists():
            source = current
        else:
            # Se busca en el directorio del TOML y en la raiz del proyecto:
            # si el TOML se ha movido a otra carpeta, esto lo arregla.
            for directorio in (base, PACKAGE_ROOT.resolve()):
                for name in DEFAULT_SOURCE_CANDIDATES:
                    candidate = directorio / name
                    if candidate.exists():
                        source = candidate
                        break
                if source is not None:
                    break
    if source is not None:
        config["source"]["path"] = _portable_path(source, base)
        mode = config["display"]["mode"]
        suffix = source.suffix.lower()
        if suffix == ".gif" and mode == "image":
            config["display"]["mode"] = "gif"
        elif suffix != ".gif" and mode == "gif":
            config["display"]["mode"] = "image"

    changes = _diff_keys(original, config)
    if changes:
        try:
            config_mod.save_config(config_path, config)
        except OSError as exc:
            print(f"No se pudo guardar {config_path}: {exc}", file=sys.stderr)
            return 1
        print(f"Configuracion actualizada: {config_path}")
        for key in changes:
            print(f"  {key}")
    else:
        print(f"Configuracion ya correcta: {config_path}")

    final = config_mod.resolve_source_path(config, config_path)
    usuario = config["daemon"]["control_user"] or f"el propietario de {config_path}"
    print(f"Imagen:      {final} "
          f"({'existe' if final.exists() else 'NO EXISTE'})")
    print(f"Usuario:     {usuario}")
    return 0 if final.exists() else 1



def _check_gui_stack() -> str:
    """Estado de GTK4 + libadwaita (solo informativo: la GUI es opcional)."""
    try:
        import gi

        gi.require_version("Gtk", "4.0")
        gi.require_version("Adw", "1")
        from gi.repository import Adw, Gtk

        gtk = f"{Gtk.get_major_version()}.{Gtk.get_minor_version()}"
        adw = (Adw.get_major_version(), Adw.get_minor_version())
        adw_text = f"{adw[0]}.{adw[1]}"
        if adw < (1, 4):
            return (f"GTK {gtk}, libadwaita {adw_text} "
                    "(hace falta libadwaita 1.4+ para la GUI)")
        return f"GTK {gtk}, libadwaita {adw_text}"
    except (ImportError, ValueError) as exc:
        return f"NO DISPONIBLE ({exc})"


def _device_group(node: Path) -> str:
    """Grupo con acceso al nodo del dispositivo (vacio si no hay)."""
    try:
        import grp

        return grp.getgrgid(os.stat(str(node)).st_gid).gr_name
    except (ImportError, KeyError, OSError):
        return ""


def cmd_rebind(args) -> int:
    """Re-ata las interfaces HID del refrigerador al driver usbhid.

    Solo hace falta tras una suspension, y solo root puede escribir en
    /sys. El helper de systemd lo llama al reanudar.
    """
    from .protocol import rebind_usbhid

    config = config_mod.load_config(find_config(args.config))
    device = config["device"]
    atadas = rebind_usbhid(int(device["vendor_id"]), int(device["product_id"]))
    if atadas:
        print(f"Interfaces re-atadas: {', '.join(atadas)}")
        return 0
    if os.geteuid() != 0:
        print("No se ha re-atado nada: hace falta root para escribir en /sys")
        return 1
    print("No habia interfaces que re-atar")
    return 0


def cmd_doctor(args) -> int:
    from . import imaging
    from .protocol import find_devices

    config_path = find_config(args.config)
    config = config_mod.load_config(config_path)
    ok = True

    print("Diagnostico de lcd-tuf")
    print("-" * 40)
    print(f"Python:      {sys.version.split()[0]}")
    print(f"Config:      {config_path}")

    try:
        import PIL
        print(f"Pillow:      {PIL.__version__}")
    except ImportError:
        print("Pillow:      FALTA (necesario para el dashboard)")
        ok = False

    print(f"ffmpeg:      {imaging.FFMPEG or 'FALTA (se usara Pillow)'}")

    # La GUI es opcional: el daemon y la CLI funcionan sin ella, asi que
    # aqui solo se informa del estado del stack GTK4 + libadwaita.
    print(f"GUI (GTK4):  {_check_gui_stack()}")

    pid = int(config["device"]["product_id"])
    init_node, bulk_node = find_devices(pid)

    # El servicio corre como root: si esta hablando con el dispositivo, el
    # acceso esta bien aunque este comando corra como usuario normal.
    daemon_status = None
    socket_path = _socket_for(config, config_path)
    try:
        response = ControlClient(socket_path).request({"cmd": "status"})
        daemon_status = response.get("status")
    except DaemonUnavailable:
        daemon_status = None

    if daemon_status and daemon_status.get("connected"):
        print(f"Dispositivo: init={daemon_status.get('init_node')} "
              f"bulk={daemon_status.get('bulk_node')}")
        # En modo usuario el daemon abre el panel con el grupo del
        # dispositivo, no con root.
        print("Permisos:    OK (el servicio tiene el dispositivo abierto)")
    elif init_node and bulk_node:
        print(f"Dispositivo: init={init_node} bulk={bulk_node}")
        readable = os.access(str(init_node), os.R_OK | os.W_OK)
        grupo = _device_group(init_node)
        print(f"Grupo:       {grupo or 'sin grupo de acceso'}")
        if not readable:
            print("Permisos:    SIN ACCESO (instala la regla udev con "
                  "scripts/install.sh)")
            ok = False
        else:
            print("Permisos:    OK")
    else:
        print("Dispositivo: NO ENCONTRADO")
        ok = False

    source = config_mod.resolve_source_path(config, config_path)
    if Path(source).exists():
        print(f"Imagen:      {source}")
    else:
        print(f"Imagen:      NO EXISTE ({source})")
        ok = False

    socket_path = _socket_for(config, config_path)
    if daemon_status:
        print(f"Daemon:      activo ({socket_path}), "
              f"estado={daemon_status.get('state')}")
    elif Path(socket_path).exists():
        print(f"Daemon:      socket existe pero no responde ({socket_path})")
    else:
        print(f"Daemon:      inactivo (sin socket {socket_path})")

    print("-" * 40)
    print("Todo correcto." if ok else "Hay problemas que resolver.")
    return 0 if ok else 1


# ----------------------------------------------------------------------
# Parser
# ----------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="lcd-tuf",
        description="Control del LCD del ASUS TUF Gaming LC III 360 ARGB",
    )
    parser.add_argument("--config", help="Ruta del fichero de configuracion TOML")
    sub = parser.add_subparsers(dest="command", required=True)

    show = sub.add_parser("show", help="Envia una imagen al LCD")
    show.add_argument("image", nargs="?", help="Ruta de la imagen o GIF")
    show.add_argument("--mode", choices=config_mod.MODES, help="Modo de visualizacion")
    show.add_argument("--gif", action="store_true", help="Animar un GIF")
    show.add_argument("--temps", action="store_true", help="Mostrar temperaturas")
    show.add_argument("--overlay", action="store_true", help="Imagen con temperaturas")
    show.add_argument("--raw", action="store_true", help="Enviar el JPEG sin convertir")
    show.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=None)
    show.add_argument("--interval", type=float, help="Segundos entre re-envios")
    show.add_argument("--brightness", type=int, choices=range(0, 101),
                      metavar="0-100", help="Brillo del panel")
    show.add_argument("--ack-timeout", type=float, help="Segundos esperando el ack")
    show.add_argument("--pid", type=lambda v: int(v, 0), help="USB Product ID")
    show.add_argument("--once", action="store_true", help="Enviar una vez y salir")
    show.add_argument("--preview", action="store_true",
                      help="Guardar una copia de lo que se envia")
    show.set_defaults(func=cmd_show)

    daemon = sub.add_parser("daemon", help="Ejecuta el servicio que mantiene el LCD")
    daemon.add_argument("--socket", help="Ruta del socket de control")
    daemon.set_defaults(func=cmd_daemon)

    gui = sub.add_parser("gui", help="Abre la interfaz grafica")
    gui.set_defaults(func=cmd_gui)

    status = sub.add_parser("status", help="Estado del daemon")
    status.add_argument("--socket", help="Ruta del socket de control")
    status.add_argument("--json", action="store_true", help="Salida en JSON")
    status.set_defaults(func=cmd_status)

    stop = sub.add_parser("stop", help="Detiene el daemon")
    stop.add_argument("--socket", help="Ruta del socket de control")
    stop.set_defaults(func=cmd_stop)

    doctor = sub.add_parser("doctor", help="Comprueba el entorno y el dispositivo")
    doctor.set_defaults(func=cmd_doctor)

    rebind = sub.add_parser(
        "rebind",
        help="Re-ata las interfaces USB del panel (necesita root)",
    )
    rebind.set_defaults(func=cmd_rebind)

    init = sub.add_parser(
        "init",
        help="Prepara la configuracion para esta maquina",
    )
    init.add_argument("--user", help="Usuario que puede hablar con el socket")
    init.add_argument("--source", help="Imagen o GIF que se envia al panel")
    init.set_defaults(func=cmd_init)

    return parser


def legacy_main(argv: list[str] | None = None) -> int:
    """Parser antiguo de lcd-show.py, compatible con los flags del README."""
    parser = argparse.ArgumentParser(
        prog="lcd-show.py",
        description="Show an image on the ASUS LCD cooler (modo legacy)",
    )
    parser.add_argument("image", nargs="?", type=Path,
                        help="Path to input image (not needed with --temps)")
    parser.add_argument("--interval", type=float, default=2.0,
                        help="Re-upload interval in seconds (default: 2)")
    parser.add_argument("--once", action="store_true",
                        help="Upload once and exit")
    parser.add_argument("--pid", type=lambda v: int(v, 0), default=0x1C7B,
                        help="USB Product ID (hex, default 0x1c7b)")
    parser.add_argument("--raw", action="store_true",
                        help="Skip ffmpeg conversion (send JPEG as-is)")
    parser.add_argument("--gif", action="store_true",
                        help="Animate an animated GIF by cycling its frames")
    parser.add_argument("--temps", action="store_true",
                        help="Show live CPU/GPU/NVMe temperatures")
    parser.add_argument("--overlay", action="store_true",
                        help="Show an image with live temperatures overlaid on it")
    parser.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=0,
                        help="Rotate the image in degrees")
    parser.add_argument("--brightness", type=int, choices=range(0, 101),
                        metavar="0-100", help="Brillo del panel")
    parser.add_argument("--init-node", type=Path,
                        help="Explicit init hidraw node")
    parser.add_argument("--bulk-node", type=Path,
                        help="Explicit bulk hidraw node")
    parser.add_argument("--ack-timeout", type=float, default=2.0,
                        help="Seconds to wait for device ack")
    parser.add_argument("--config", help="Ruta del TOML de configuracion")
    args = parser.parse_args(argv)

    if not args.temps and not args.image:
        parser.error("an image path is required (or use --temps)")
    if args.gif and args.raw:
        parser.error("--gif and --raw cannot be combined")
    if args.temps and (args.gif or args.raw):
        parser.error("--temps cannot be combined with --gif or --raw")
    if args.overlay and (args.temps or args.raw or not args.image):
        parser.error("--overlay needs an image and cannot be combined with "
                     "--temps or --raw")

    config_path = find_config(args.config)
    config = _build_config(args, config_path)
    engine = DisplayEngine(config, config_path)
    if args.init_node or args.bulk_node:
        engine.init_override = args.init_node
        engine.bulk_override = args.bulk_node

    if not engine.connect():
        print(f"Error: {engine.last_error}", file=sys.stderr)
        return 1

    print(f"Init node: {engine.init_node}")
    print(f"Bulk node: {engine.bulk_node}")

    if args.once:
        ok = engine.send_cycle()
        engine.close()
        print("Upload OK - check your LCD screen!" if ok
              else "Enviado sin confirmacion del dispositivo (non-fatal)")
        return 0

    stop = threading.Event()

    def handle_signal(signum, frame):
        stop.set()

    signal.signal(signal.SIGINT, handle_signal)
    signal.signal(signal.SIGTERM, handle_signal)

    engine.run(stop)
    engine.close()
    print(f"\nStopped after {engine.frames_sent} upload(s)")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValueError as exc:
        # Un TOML que no parsea no es un fallo del programa: es un
        # problema del fichero, y hay que decirlo sin traceback.
        print(f"Error de configuracion: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
