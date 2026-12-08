"""Cliente del socket de control del daemon."""

from __future__ import annotations

import json
import socket
from pathlib import Path


class DaemonUnavailable(RuntimeError):
    """El daemon no esta escuchando."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later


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
                while True:
                    data = sock.recv(65536)
                    if not data:
                        break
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
