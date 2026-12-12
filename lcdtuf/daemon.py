"""Daemon que mantiene el LCD encendido y expone un socket de control.

El daemon corre como root (necesario para abrir /dev/hidrawN) y escucha en un
socket UNIX dentro de runtime_dir. La GUI y la CLI se comunican con el usando
JSON delimitado por saltos de linea.
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path

from . import config as config_mod
from .engine import DisplayEngine

DEFAULT_RUNTIME_DIR = "/run/lcd-tuf"

# Limite de una peticion del socket de control (1 MB) y de clientes
# concurrentes: el daemon corre como root y no puede quedar a merced de
# cualquier proceso local.
MAX_REQUEST_BYTES = 1_000_000
MAX_REPLY_BYTES = 4_000_000
MAX_CLIENTS = 8

LOG_LEVELS = {"debug": 10, "info": 20, "warn": 30, "warning": 30, "error": 40}

COLORS = {
    "debug": "\033[38;5;244m",
    "info": "\033[38;5;39m",
    "warn": "\033[38;5;214m",
    "error": "\033[38;5;203m",
}
RESET = "\033[0m"


class Logger:
    """Log con niveles; el color solo se usa si la salida es una terminal."""

    def __init__(self, level: str = "info", color: bool = True):
        self.set_level(level)
        self.color = color

    def set_level(self, level: str) -> None:
        self.level = LOG_LEVELS.get(str(level).lower(), LOG_LEVELS["info"])

    def __call__(self, message: str, level: str = "info") -> None:
        if LOG_LEVELS.get(level, LOG_LEVELS["info"]) < self.level:
            return
        prefix = f"[lcd-tuf] "
        if self.color and sys.stdout.isatty():
            prefix = f"{COLORS.get(level, '')}{prefix}{RESET}"
        print(f"{prefix}{message}", flush=True)


_log = Logger()


class LcdDaemon:
    def __init__(self, config: dict, config_path: Path | str | None = None,
                 socket_path: Path | str | None = None,
                 preview_path: Path | str | None = None,
                 runtime_dir: Path | str | None = None, logger=_log):
        self.config = config
        self.config_path = Path(config_path) if config_path else None
        self.log = logger
        daemon_cfg = config.get("daemon", {})
        self.runtime_dir = self._safe_runtime_dir(runtime_dir, daemon_cfg)
        self.socket_path = self._safe_socket_path(socket_path, daemon_cfg)
        self._preview_override = Path(preview_path) if preview_path else None
        self.preview_path = self._safe_preview_path()
        self.engine = DisplayEngine(config, self.config_path, self.preview_path,
                                     logger=self.log)
        self._stop = threading.Event()
        self._server: socket.socket | None = None
        self._threads: list[threading.Thread] = []
        # Inodo del socket que enlazamos: para no borrar, al parar, el
        # socket de otro daemon que se haya puesto en su lugar.
        self._socket_inode: int | None = None
        # Tope de clientes concurrentes del socket de control.
        self._client_slots = threading.BoundedSemaphore(MAX_CLIENTS)
        # Serializa los cambios de configuracion: el watcher del TOML y
        # los comandos del socket pueden tocar la config a la vez.
        self._config_lock = threading.Lock()

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------
    def _prepare_runtime_dir(self) -> None:
        """Crea el directorio de trabajo y le da permisos solo si es nuevo.

        Un directorio que ya existia puede tener permisos restrictivos a
        proposito (por ejemplo /run/sshd): relajarlos porque el TOML
        lo nombra seria cambiar los permisos de algo de root.
        """
        existed = self.runtime_dir.exists()
        self.runtime_dir.mkdir(parents=True, exist_ok=True)
        if existed:
            return
        try:
            os.chmod(self.runtime_dir, 0o755)
        except OSError:
            pass

    def start(self) -> None:
        self._prepare_runtime_dir()
        self._start_control_server()
        thread = threading.Thread(target=self._engine_loop, name="engine",
                                  daemon=True)
        thread.start()
        self._threads.append(thread)
        watcher = threading.Thread(target=self._watch_config, name="config-watch",
                                   daemon=True)
        watcher.start()
        self._threads.append(watcher)
        self.log(f"Daemon iniciado. Socket: {self.socket_path}")

    def _engine_loop(self) -> None:
        try:
            self.engine.run(self._stop)
        except Exception as exc:
            self.log(f"El motor se detuvo: {exc}", "error")

    def _config_mtime(self):
        if not self.config_path:
            return None
        try:
            return Path(self.config_path).stat().st_mtime
        except OSError:
            return None

    def _watch_config(self) -> None:
        """Recarga el TOML solo cuando cambia en disco."""
        last = self._config_mtime()
        while not self._stop.is_set():
            try:
                interval = max(
                    0.2,
                    float(self.config.get("refresh", {}).get(
                        "reload_check_interval_ms", 500)) / 1000.0,
                )
            except (TypeError, ValueError):
                interval = 0.5
            self._stop.wait(interval)
            if not self.config_path:
                continue
            current = self._config_mtime()
            if current is None or current == last:
                continue
            last = current
            result = self._reload()
            if result.get("ok"):
                self.log("Configuracion recargada desde disco")
            else:
                self.log(f"Configuracion no valida: {result.get('error')}",
                         "warn")

    def stop(self) -> None:
        self._stop.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        # El motor se para antes de borrar su directorio temporal: si no,
        # puede estar escribiendo en el mientras lo borras.
        for hilo in self._threads:
            if hilo.name == "engine" and hilo.is_alive():
                hilo.join(timeout=5.0)
        self.engine.close()
        try:
            # Solo se borra el socket que enlazamos nosotros: si otro
            # daemon se ha puesto en su lugar, su socket se deja intacto.
            if self.socket_path.exists() and self._socket_inode is not None:
                if os.stat(self.socket_path).st_ino == self._socket_inode:
                    self.socket_path.unlink()
        except OSError:
            pass
        self.log("Daemon detenido")

    def wait(self) -> None:
        try:
            while not self._stop.is_set():
                time.sleep(0.5)
        except KeyboardInterrupt:
            self.stop()

    # ------------------------------------------------------------------
    # Socket de control
    # ------------------------------------------------------------------
    def _bind_control_socket(self, server: socket.socket) -> None:
        """Enlaza el socket sin dejar una ventana de permisos abiertos.

        El socket nace con los permisos del umask del proceso. Con 0177
        nace en 0600 (solo el dueno), de modo que entre el bind() y el
        chmod posterior nadie mas puede conectarse.
        """
        umask_anterior = os.umask(0o177)
        try:
            server.bind(str(self.socket_path))
        finally:
            os.umask(umask_anterior)

    def _start_control_server(self) -> None:
        if self.socket_path.exists():
            if self._socket_is_alive():
                raise RuntimeError(
                    f"Ya hay un daemon escuchando en {self.socket_path}")
            try:
                self.socket_path.unlink()
            except OSError:
                pass
        self.socket_path.parent.mkdir(parents=True, exist_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._bind_control_socket(server)
        server.listen(8)
        server.settimeout(0.5)
        self._server = server
        try:
            self._socket_inode = os.stat(self.socket_path).st_ino
        except OSError:
            self._socket_inode = None
        self._apply_socket_permissions()
        thread = threading.Thread(target=self._accept_loop, name="control",
                                  daemon=True)
        thread.start()
        self._threads.append(thread)

    def _socket_is_alive(self) -> bool:
        """True si alguien esta escuchando ya en el socket.

        Un socket que nadie escucha se puede borrar: es un fichero
        huerfano de un daemon que murio. Si responde, el daemon esta vivo
        y hay que negarse a arrancar para no robarle el socket.
        """
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            probe.settimeout(0.5)
            probe.connect(str(self.socket_path))
        except (OSError, socket.timeout):
            return False
        finally:
            probe.close()
        return True

    def _resolve_control_user(self) -> str:
        """Usuario que puede hablar con el socket de control.

        Si [daemon].control_user esta vacio se deduce del propietario del
        fichero de configuracion: asi el servicio funciona en cualquier
        maquina sin editar el TOML a mano. Si tampoco hay un usuario util
        (por ejemplo, el repositorio es de root) se devuelve "" y el socket
        queda accesible para cualquiera.
        """
        configured = str((self.config.get("daemon", {}) or {}).get(
            "control_user") or "").strip()
        if configured:
            return configured
        if not self.config_path:
            return ""
        try:
            import pwd

            uid = Path(self.config_path).stat().st_uid
            if uid == 0:
                return ""
            return pwd.getpwuid(uid).pw_name
        except (ImportError, KeyError, OSError):
            return ""

    def _safe_runtime_dir(self, runtime_dir, daemon_cfg) -> Path:
        """Elige el directorio de trabajo del daemon.

        El runtime_dir viene del TOML, que puede escribir un usuario sin
        privilegios. Si el daemon corre como root, solo se acepta un
        directorio bajo /run: el root no debe crear directorios donde le
        digan.
        """
        elegido = runtime_dir or daemon_cfg.get("runtime_dir")
        if not elegido:
            return Path(DEFAULT_RUNTIME_DIR)
        candidato = Path(elegido)
        if os.geteuid() == 0:
            try:
                resuelto = candidato.resolve()
            except OSError:
                resuelto = candidato
            if not str(resuelto).startswith("/run/"):
                self.log(f"runtime_dir fuera de /run ({resuelto}): se usa "
                         f"{DEFAULT_RUNTIME_DIR}", "warn")
                return Path(DEFAULT_RUNTIME_DIR)
        return candidato

    def _safe_socket_path(self, socket_path, daemon_cfg) -> Path:
        """El socket vive dentro del runtime_dir, nunca fuera."""
        elegido = socket_path or daemon_cfg.get("socket_path")
        if not elegido:
            return self.runtime_dir / "control.sock"
        candidato = Path(elegido)
        try:
            resuelto = candidato.resolve()
            base = self.runtime_dir.resolve()
        except OSError:
            return self.runtime_dir / "control.sock"
        if resuelto != base and base not in resuelto.parents:
            self.log(f"El socket fuera de {base}: se usa el del runtime_dir",
                     "warn")
            return self.runtime_dir / "control.sock"
        return candidato

    def _safe_preview_path(self) -> Path:
        """Confirma que la vista previa se escribe dentro del runtime_dir.

        El daemon corre como root: si el TOML puede poner la vista previa
        en cualquier ruta, el root crea directorios y escribe ficheros
        donde le digan. Fuera del runtime_dir se cae al destino de por
        defecto, dentro de /run/lcd-tuf.
        """
        runtime = self.runtime_dir.resolve()
        daemon_cfg = self.config.get("daemon", {}) or {}
        candidato = self._preview_override or daemon_cfg.get("preview_path")
        if candidato:
            candidato = Path(candidato)
            try:
                resuelto = candidato.resolve()
            except OSError:
                resuelto = candidato
            if resuelto == runtime or runtime in resuelto.parents:
                return candidato
        destino = runtime / "preview.png"
        if candidato:
            self.log(f"La vista previa fuera de {runtime}: se usa {destino}",
                     "warn")
        return destino

    def _refresh_preview_path(self) -> None:
        """Recalcula la ruta de la vista previa tras un cambio de config."""
        self.preview_path = self._safe_preview_path()
        self.engine.preview_path = self.preview_path

    def _apply_socket_permissions(self) -> None:
        """Deja el socket accesible solo por el usuario configurado.

        Si no se puede resolver el usuario, el socket se queda en 0600.
        Nunca 0666: el daemon corre como root en el modo root, y un socket
        escribible por cualquiera permite reconfigurar el panel, pausar el
        envio o apagar el servicio.
        """
        user = self._resolve_control_user()
        try:
            if user:
                import pwd

                entry = pwd.getpwnam(user)
                # El grupo tambien se ajusta: dejarlo en root abriria el
                # socket a cualquiera del grupo root.
                os.chown(self.socket_path, entry.pw_uid, entry.pw_gid)
                os.chmod(self.socket_path, 0o660)
                return
        except (KeyError, OSError) as exc:
            self.log(f"No se pudo ajustar el propietario del socket: {exc}")
        try:
            os.chmod(self.socket_path, 0o600)
        except OSError:
            pass
        if os.geteuid() == 0:
            self.log("El socket de control queda solo para root: configura "
                     "[daemon].control_user para que la GUI pueda conectarse",
                     "warn")
        else:
            self.log("El socket de control queda solo para el usuario del "
                     "servicio: configura [daemon].control_user si la GUI "
                     "no puede conectarse", "warn")

    def _accept_loop(self) -> None:
        while not self._stop.is_set() and self._server is not None:
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            # Sin tope de clientes, un proceso local puede agotar los
            # hilos del daemon simplemente abriendo conexiones.
            if not self._client_slots.acquire(blocking=False):
                self.log("Demasiados clientes en el socket de control",
                         "warn")
                try:
                    conn.close()
                except OSError:
                    pass
                continue
            threading.Thread(target=self._client_loop, args=(conn,),
                             daemon=True).start()

    def _client_loop(self, conn: socket.socket) -> None:
        try:
            self._handle_client(conn)
        finally:
            self._client_slots.release()

    def _control_uid(self) -> int | None:
        """UID del usuario de control, o None si no se puede resolver."""
        user = self._resolve_control_user()
        if not user:
            return None
        try:
            import pwd

            return pwd.getpwnam(user).pw_uid
        except (ImportError, KeyError):
            return None

    def _peer_allowed(self, uid: int) -> bool:
        """True si el proceso del otro lado puede hablar con el daemon.

        root siempre puede (es quien ejecuta el servicio). El resto solo
        si su UID coincide con el del usuario de control.
        """
        if uid == 0:
            return True
        control = self._control_uid()
        return control is not None and uid == control

    @staticmethod
    def _peer_uid(conn: socket.socket) -> int | None:
        """UID del proceso conectado, o None si no se puede averiguar."""
        if not hasattr(socket, "SO_PEERCRED"):
            return None
        try:
            import struct

            datos = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                    struct.calcsize("3i"))
            _pid, uid, _gid = struct.unpack("3i", datos)
            return uid
        except (OSError, ValueError):
            return None

    def _handle_client(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(10.0)
            try:
                uid = self._peer_uid(conn)
                if uid is not None and not self._peer_allowed(uid):
                    self.log(f"Usuario no autorizado en el socket: uid={uid}",
                             "warn")
                    self._reply(conn, {"ok": False,
                                       "error": "Usuario no autorizado"})
                    return
                data = b""
                while b"\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    # El limite se comprueba ANTES de anexar: si se
                    # comprueba despues, una peticion enorme se traga
                    # memoria antes de rechazarse.
                    if len(data) + len(chunk) > MAX_REQUEST_BYTES:
                        self._reply(conn, {"ok": False,
                                           "error": "Peticion demasiado grande"})
                        return
                    data += chunk
                raw = data.decode("utf-8", "replace").strip()
                if not raw:
                    return
                lineas = [linea for linea in raw.splitlines() if linea.strip()]
                if len(lineas) > 1:
                    self._reply(conn, {"ok": False,
                                       "error": "Peticion invalida: datos de mas"})
                    return
                try:
                    request = json.loads(lineas[0])
                except json.JSONDecodeError:
                    self._reply(conn, {"ok": False, "error": "JSON invalido"})
                    return
                response = self._dispatch(request)
                self._reply(conn, response)
            except (OSError, socket.timeout) as exc:
                self.log(f"Error en el socket de control: {exc}")

    def _reply(self, conn: socket.socket, payload: dict) -> None:
        try:
            conn.sendall((json.dumps(payload) + "\n").encode("utf-8"))
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Comandos
    # ------------------------------------------------------------------
    def _dispatch(self, request: dict) -> dict:
        cmd = request.get("cmd", "")
        if cmd == "ping":
            return {"ok": True, "pid": os.getpid()}
        if cmd == "status":
            return {"ok": True, "status": self.status()}
        if cmd == "apply":
            return self._apply(request.get("config") or {})
        if cmd == "reload":
            return self._reload()
        if cmd == "pause":
            self.engine.set_paused(True)
            return {"ok": True}
        if cmd == "resume":
            self.engine.set_paused(False)
            return {"ok": True}
        if cmd == "cycle":
            self.engine.request_cycle()
            return {"ok": True}
        if cmd == "shutdown":
            threading.Thread(target=self._stop.set, daemon=True).start()
            return {"ok": True}
        return {"ok": False, "error": f"Comando desconocido: {cmd}"}

    def _apply(self, payload: dict) -> dict:
        with self._config_lock:
            # Primero se validan las claves: el socket acepta un
            # diccionario arbitrario y una clave desconocida puede inyectar
            # tablas nuevas en el TOML.
            key_problems = config_mod.validate_config_keys(payload)
            if key_problems:
                return {"ok": False, "error": "; ".join(key_problems)}
            # Estas claves son de despliegue: el socket no puede mover el
            # runtime_dir, el socket de control ni la vista previa.
            daemon_payload = payload.get("daemon") or {}
            if isinstance(daemon_payload, dict):
                actual = self.config.get("daemon", {}) or {}
                for clave in ("runtime_dir", "socket_path", "preview_path",
                              "control_user"):
                    valor = daemon_payload.get(clave)
                    if valor is not None and valor != actual.get(clave):
                        return {"ok": False,
                                "error": (f"daemon.{clave} es de despliegue y "
                                          "no se puede cambiar desde el socket")}
            merged = config_mod._deep_merge(self.config, payload)
            problems = config_mod.validate_config(merged, self.config_path)
            if problems:
                return {"ok": False, "error": "; ".join(problems)}
            # El TOML se escribe ANTES de actualizar la config en memoria:
            # asi, si el watcher delega recarga ahora, lee lo mismo que
            # acabamos de aplicar y no lo pisa con un valor viejo.
            if self.config_path:
                try:
                    # Solo se reescribe si los datos cambian: asi los
                    # comentarios que hayas puesto a mano no se pierden.
                    current = config_mod.load_config(self.config_path)
                    if current != merged:
                        config_mod.save_config(self.config_path, merged)
                except (OSError, ValueError) as exc:
                    self.log(f"No se pudo guardar la configuracion: {exc}",
                             "warn")
            self.config = merged
            self._apply_log_settings()
            self._apply_socket_permissions()
            self._refresh_preview_path()
            self.engine.set_config(merged)
            return {"ok": True, "status": self.status()}

    def _reload(self) -> dict:
        if not self.config_path:
            return {"ok": False, "error": "El daemon no tiene fichero de configuracion"}
        with self._config_lock:
            try:
                fresh = config_mod.load_config(self.config_path)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            problems = config_mod.validate_config(fresh, self.config_path)
            if problems:
                return {"ok": False, "error": "; ".join(problems)}
            self.config = fresh
            self._apply_log_settings()
            self._apply_socket_permissions()
            self._refresh_preview_path()
            self.engine.set_config(fresh)
            return {"ok": True, "status": self.status()}

    def _apply_log_settings(self) -> None:
        logging_cfg = self.config.get("logging", {}) or {}
        if isinstance(self.log, Logger):
            self.log.set_level(logging_cfg.get("level", "info"))
            self.log.color = bool(logging_cfg.get("color", True))

    def status(self) -> dict:
        status = self.engine.status()
        status["pid"] = os.getpid()
        status["config_path"] = str(self.config_path) if self.config_path else None
        status["socket_path"] = str(self.socket_path)
        status["config"] = self.config
        return status


def run_daemon(config_path: Path | str | None = None,
               socket_path: Path | str | None = None) -> int:
    """Arranca el daemon en primer plano (usado por systemd)."""
    try:
        config = config_mod.load_config(config_path)
    except ValueError as exc:
        _log(f"Error de configuracion: {exc}")
        return 2

    daemon = LcdDaemon(config, config_path, socket_path)
    try:
        daemon.start()
    except RuntimeError as exc:
        _log(str(exc), "error")
        return 1
    except OSError as exc:
        # Lo normal es que el servicio se ejecute con su propio usuario y
        # que /run/lcd-tuf lo cree systemd. Si el directorio es de otro o
        # no se puede crear, se dice que es y que se puede hacer al
        # respecto en vez de soltar un traceback.
        _log(f"No se pudo preparar {daemon.runtime_dir}: {exc}", "error")
        if os.geteuid() != 0:
            _log("El servicio deberia correr como tu usuario y crear su "
                 "directorio con systemd. Si sigue asi, reinstala con "
                 "sudo ./scripts/install.sh (o con --root si prefieres el "
                 "modo antiguo).", "error")
        return 1

    def handle_signal(signum, frame):
        _log(f"Senal {signum} recibida, cerrando...")
        daemon.stop()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    daemon.wait()
    return 0


if __name__ == "__main__":
    sys.exit(run_daemon())
