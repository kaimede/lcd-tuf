"""Cliente del socket de control del daemon."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import socket
import threading
from pathlib import Path

# Tope de la respuesta del daemon (4 MB): el estado incluye la
# configuracion completa, pero no tiene por que ser mas grande.
MAX_REPLY_BYTES = 4_000_000

# Socket de control por defecto.
DEFAULT_SOCKET_PATH = "/run/lcd-tuf/control.sock"

# Timeout del poll de estado: el daemon esta en un socket UNIX local, asi
# que 30 s solo tienen sentido para una transferencia grande. Si el daemon
# esta vivo pero atascado, la GUI no puede quedarse esperando ese tiempo.
STATUS_TIMEOUT = 3.0

# Un apply si puede tardar mas: el daemon reescribe el TOML y reinicia.
APPLY_TIMEOUT = 30.0


class DaemonUnavailable(RuntimeError):
    """El daemon no esta escuchando."""


class ControlClient:
    def __init__(self, socket_path: Path | str, timeout: float = 30.0):
        self.socket_path = str(socket_path)
        self.timeout = timeout

    def request(self, payload: dict, timeout: float | None = None) -> dict:
        """Envia una peticion y devuelve la respuesta del daemon.

        `timeout` pisa el timeout del cliente para esta llamada.
        """
        espera = self.timeout if timeout is None else timeout
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(espera)
                sock.connect(self.socket_path)
                sock.sendall((json.dumps(payload) + "\n").encode("utf-8"))
                chunks = []
                total = 0
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
                    total += len(data)
                    # El daemon incrusta la configuracion en la respuesta:
                    # sin tope, un daemon hostil podria hacer que el
                    # cliente se coma toda la memoria.
                    if total > MAX_REPLY_BYTES:
                        raise DaemonUnavailable(
                            "Respuesta demasiado grande del daemon")
                    chunks.append(data)
                    if b"\n" in data:
                        break
        except (OSError, socket.timeout) as exc:
            raise DaemonUnavailable(str(exc)) from exc
        raw = b"".join(chunks).decode("utf-8", "replace").strip()
        if not raw:
            return {}
        try:
            return json.loads(raw.splitlines()[0])
        except json.JSONDecodeError:
            return {"ok": False, "error": "Respuesta invalida del daemon"}

    def ping(self) -> bool:
        try:
            return bool(self.request({"cmd": "ping"}).get("ok"))
        except DaemonUnavailable:
            return False


def socket_path_from_config(config: dict) -> str:
    """Ruta del socket de control que dice la configuracion."""
    daemon_cfg = (config or {}).get("daemon") or {}
    return str(daemon_cfg.get("socket_path") or DEFAULT_SOCKET_PATH)


def response_ok(response) -> bool:
    """El daemon marca los errores con ok=false.

    Sin mirar este campo, una respuesta de error se tomaria por un daemon
    en linea.
    """
    return bool((response or {}).get("ok"))


def client_for_path(path: str, previous=None,
                    timeout: float = STATUS_TIMEOUT) -> ControlClient:
    """Cliente para `path`, reutilizando `previous` si sigue siendo valido.

    El socket puede cambiar en el TOML con la ventana abierta: si la ruta
    ya no es la misma, el cliente viejo se queda hablando con un socket
    que nadie escucha.
    """
    path = str(path)
    if previous is not None and previous.socket_path == path:
        return previous
    return ControlClient(path, timeout=timeout)


def client_for(config: dict, previous=None,
               timeout: float = STATUS_TIMEOUT) -> ControlClient:
    """Cliente para el socket que declara la configuracion."""
    return client_for_path(socket_path_from_config(config), previous, timeout)


def run_in_background(client, payload: dict, callback, deliver=None,
                      timeout: float | None = None):
    """Pide algo al daemon en un hilo y entrega la respuesta.

    La llamada nunca se hace desde el hilo principal: si el daemon esta
    vivo pero atascado, la ventana se congela (S14). `deliver` recibe
    (callback, respuesta) desde el hilo del worker: en la GUI es
    `GLib.idle_add`, para que los widgets se toquen solo desde el hilo de
    GTK. Sin `deliver` la respuesta se entrega en el propio hilo.

    Devuelve el hilo, para poder esperarlo en los tests.
    """
    if deliver is None:
        def deliver(fn, *args):
            fn(*args)

    def worker():
        try:
            response = client.request(payload, timeout=timeout)
        except DaemonUnavailable:
            response = None
        except Exception:
            # Un fallo raro del cliente no puede tumbar la GUI.
            response = None
        deliver(callback, response)

    hilo = threading.Thread(target=worker, daemon=True)
    hilo.start()
    return hilo
