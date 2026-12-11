"""Cliente del socket de control del daemon."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import socket
from pathlib import Path

# Tope de la respuesta del daemon (4 MB): el estado incluye la
# configuracion completa, pero no tiene por que ser mas grande.
MAX_REPLY_BYTES = 4_000_000


class DaemonUnavailable(RuntimeError):
    """El daemon no esta escuchando."""


class ControlClient:
    def __init__(self, socket_path: Path | str, timeout: float = 30.0):
        self.socket_path = str(socket_path)
        self.timeout = timeout

    def request(self, payload: dict) -> dict:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
                sock.settimeout(self.timeout)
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
