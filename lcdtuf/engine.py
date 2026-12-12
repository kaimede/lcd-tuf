"""Motor de envio: mantiene viva la pantalla LCD.

Es la pieza compartida por la CLI, el daemon y la GUI. No depende de ninguna
interfaz grafica y se puede usar de forma sincrona (un envio) o continua.
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path

from . import dashboard, imaging
from .config import resolve_source_path
from .protocol import (
    DeviceSession,
    find_devices,
    prepare_packets,
    rebind_usbhid,
)


class DisplayEngine:
    """Prepara el contenido y lo envia al refrigerador de forma continua."""

    def __init__(self, config: dict, config_path: Path | str | None = None,
                 preview_path: Path | str | None = None, logger=None):
        self.config = config
        self.config_path = Path(config_path) if config_path else None
        self.preview_path = Path(preview_path) if preview_path else None
        self.log = logger or (lambda message, level="info": None)

        self._lock = threading.RLock()
        self._tmp = tempfile.TemporaryDirectory(prefix="lcdtuf-")
        self._tmpdir = Path(self._tmp.name)

        self.session: DeviceSession | None = None
        self.init_node: Path | None = None
        self.bulk_node: Path | None = None
        self.connected = False
        self.init_override: Path | None = None
        self.bulk_override: Path | None = None

        self._static_packets: list[bytes] | None = None
        self._frames: list[tuple[list[bytes], float]] = []
        self._base_image = None
        self._live_cache: tuple[list[bytes], bytes] | None = None
        self._live_cache_time = 0.0

        self.cycles = 0
        self.frames_sent = 0
        self.last_ack: bool | None = None
        self.last_ack_time: float | None = None
        self.last_error: str | None = None
        self.content_error: str | None = None
        self.started_at = time.time()
        self.paused = False
        self._force_cycle = threading.Event()

    # ------------------------------------------------------------------
    # Configuracion
    # ------------------------------------------------------------------
    def set_config(self, config: dict) -> None:
        with self._lock:
            anterior = self.config
            self.config = config
            # Reprocesar el contenido es caro (un GIF son decenas de
            # cuadros). Si lo unico que ha cambiado es el brillo, no hace
            # falta rehacerlo: basta con reenviar el paquete de sesion.
            if self._contenido_cambiado(anterior, config):
                self.prepare()
            self.apply_brightness()

    @staticmethod
    def _contenido_cambiado(anterior: dict, nuevo: dict) -> bool:
        """True si el contenido a enviar cambia con esta configuracion."""
        claves = (
            ("display", "mode"),
            ("display", "overlay_temps"),
            ("display", "raw"),
            ("source", "path"),
            ("source", "rotate_degrees"),
        )
        for tabla, clave in claves:
            antes = (anterior.get(tabla) or {}).get(clave)
            ahora = (nuevo.get(tabla) or {}).get(clave)
            if antes != ahora:
                return True
        return False

    def apply_brightness(self) -> bool:
        """Reenvia el paquete de sesion con el brillo configurado.

        El brillo va en el byte 4 del init, asi que basta con mandarlo de
        nuevo para que el panel lo aplique. Si la pantalla esta en pausa
        tambien funciona: el init no depende del contenido.
        """
        if not self.session or not self.session.is_open:
            return False
        try:
            self.session.send_init(self.brightness)
            return True
        except OSError as exc:
            self.last_error = f"Error aplicando el brillo: {exc}"
            self.disconnect()
            return False

    @property
    def mode(self) -> str:
        return self.config["display"]["mode"]

    @property
    def rotate(self) -> int:
        return int(self.config["source"]["rotate_degrees"])

    @property
    def interval(self) -> float:
        return max(0.05, self.config["display"]["interval_ms"] / 1000.0)

    @property
    def ack_timeout(self) -> float:
        return max(0.0, self.config["refresh"]["ack_timeout_ms"] / 1000.0)

    @property
    def brightness(self) -> int:
        """Brillo del panel (0-100). Viaja en el byte 4 del paquete de sesion."""
        try:
            value = int(self.config["display"].get("brightness", 100))
        except (TypeError, ValueError):
            return 100
        return max(0, min(100, value))

    # ------------------------------------------------------------------
    # Preparacion del contenido
    # ------------------------------------------------------------------
    def prepare(self) -> None:
        """Construye los paquetes segun el modo configurado.

        La conversion se hace FUERA del lock: con un GIF son decenas de
        cuadros, y con el lock tomado el bucle de envio no puede
        escribir nada y la pantalla se queda a oscuras. Al final el
        contenido se cambia de golpe, asi que el envio nunca ve un
        estado a medias.
        """
        with self._lock:
            self._live_cache = None
            self._live_cache_time = 0.0
        estaticos: list[bytes] | None = None
        frames: list[tuple[list[bytes], float]] = []
        base = None
        try:
            if self.mode == "gif":
                frames = self._build_gif()
            elif self.mode == "image":
                estaticos = self._build_image()
            elif self.mode == "overlay":
                base = self._build_overlay_base()
            self.content_error = None
        except Exception as exc:
            self.content_error = str(exc)
            self.log(f"Error preparando contenido: {exc}")
        with self._lock:
            self._static_packets = estaticos
            self._frames = frames
            self._base_image = base

    def _source(self) -> Path:
        return resolve_source_path(self.config, self.config_path)

    def _build_image(self) -> list[bytes]:
        source = self._source()
        if not source.exists():
            raise FileNotFoundError(f"No existe la imagen: {source}")
        out = self._tmpdir / "screen.jpg"
        if self.config["display"].get("raw"):
            data = source.read_bytes()
            # En modo raw se envia el fichero tal cual: si no es un JPEG,
            # el firmware no lo entiende y el fallo aparece mucho despues
            # y en el panel, no en el daemon.
            if not data.startswith(b"\xff\xd8\xff"):
                raise ValueError(
                    f"{source} no es un JPEG: no se puede enviar en modo raw")
            imaging.check_jpeg_size(data)
            self._write_preview(source)
        else:
            # El frame enviado va rotado (para compensar el giro del panel);
            # la vista previa se guarda sin rotar, que es lo que se ve en el
            # LCD.
            imaging.convert_image(source, out, self.rotate,
                                  quality_key=str(source))
            data = out.read_bytes()
            self._write_preview(dashboard.load_base_image(source, 0))
        return prepare_packets(data)

    def _build_overlay_base(self):
        source = self._source()
        if not source.exists():
            raise FileNotFoundError(f"No existe la imagen: {source}")
        return dashboard.load_base_image(source, 0)

    def _build_gif(self) -> list[tuple[list[bytes], float]]:
        source = self._source()
        if not source.exists():
            raise FileNotFoundError(f"No existe el GIF: {source}")
        # Los cuadros se extraen SIN rotar: se componen en orientacion
        # LCD y el frame completo se rota al enviarlo.
        frames = imaging.extract_gif_frames(source, self._tmpdir, 0)
        if not frames:
            raise ValueError("El GIF no contiene cuadros")
        overlay = bool(self.config["display"].get("overlay_temps"))
        unit = (self.config.get("dashboard", {}) or {}).get(
            "temperature_unit", "celsius")
        resultado: list[tuple[list[bytes], float]] = []
        for index, (path, delay) in enumerate(frames):
            if overlay:
                base = dashboard.load_base_image(path)
                imagen = dashboard.overlay_temps(base, unit=unit)
                png = self._tmpdir / f"gifov_{index:04d}.png"
                imagen.save(png)
                jpeg = self._tmpdir / f"gifov_{index:04d}.jpg"
                imaging.convert_image(png, jpeg, self.rotate,
                                      quality_key=str(source))
            else:
                jpeg = self._tmpdir / f"gif_{index:04d}.jpg"
                imaging.convert_image(path, jpeg, self.rotate,
                                      quality_key=str(source))
            datos = jpeg.read_bytes()
            resultado.append((prepare_packets(datos), delay))
        if resultado:
            # La vista previa es el primer cuadro tal como se vera en el LCD.
            if overlay:
                self._write_preview(self._tmpdir / "gifov_0000.png")
            else:
                self._write_preview(dashboard.load_base_image(frames[0][0], 0))
        return resultado

    def _write_preview(self, image) -> None:
        """Guarda una copia PNG de lo que se envia, para la vista previa.

        Acepta una ruta o una imagen de Pillow: el modo imagen compone la
        tarjeta en memoria y la pasa aqui.
        """
        if not self.preview_path:
            return
        try:
            from PIL import Image

            self.preview_path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(image, Image.Image):
                image.convert("RGB").save(self.preview_path, format="PNG")
            else:
                with Image.open(image) as im:
                    im.convert("RGB").save(self.preview_path, format="PNG")
            self._relax_preview_permissions()
        except Exception as exc:
            # El error no se traga: si la vista previa no sale, hay que
            # saberlo (antes se perdia en silencio).
            self.content_error = str(exc)
            self.log(f"No se pudo escribir la vista previa: {exc}", "warn")

    def _relax_preview_permissions(self) -> None:
        """Ajusta los permisos de la vista previa.

        En el modo root el daemon escribe como root y la GUI corre con
        otro usuario: 0644 para que la pueda leer. Sin root es el mismo
        usuario, asi que se queda en 0600 (lo que pide el UMask de la
        unidad).
        """
        import os
        try:
            modo = 0o644 if os.geteuid() == 0 else 0o600
            os.chmod(self.preview_path, modo)
        except OSError:
            pass

    # ------------------------------------------------------------------
    # Dispositivo
    # ------------------------------------------------------------------
    def connect(self) -> bool:
        """Abre (o reabre) la sesion con el refrigerador."""
        with self._lock:
            if self.session and self.session.is_open:
                return True
            device_cfg = self.config["device"]
            pid = int(device_cfg["product_id"])
            vid = int(device_cfg["vendor_id"])
            if self.init_override and self.bulk_override:
                init_node, bulk_node = self.init_override, self.bulk_override
            else:
                init_node, bulk_node = find_devices(
                    pid, vid,
                    int(device_cfg["interface_init"]),
                    int(device_cfg["interface_bulk"]),
                )
                if not init_node or not bulk_node:
                    # Tras un suspend/resume el driver puede quedar desatado.
                    rebound = rebind_usbhid(vid, pid)
                    if rebound:
                        self.log(f"Interfaces re-atadas a usbhid: {', '.join(rebound)}")
                        init_node, bulk_node = find_devices(
                            pid, vid,
                            int(device_cfg["interface_init"]),
                            int(device_cfg["interface_bulk"]),
                        )
            if not init_node or not bulk_node:
                self.last_error = "No se encontraron los nodos hidraw del LCD"
                return False
            try:
                session = DeviceSession(init_node, bulk_node)
                session.open()
            except OSError as exc:
                self.last_error = f"No se pudo abrir el dispositivo: {exc}"
                return False
            self.session = session
            self.init_node = init_node
            self.bulk_node = bulk_node
            self.connected = True
            self.last_error = None
            self.log(f"Conectado: init={init_node} bulk={bulk_node}")
            return True

    def disconnect(self) -> None:
        with self._lock:
            if self.session:
                self.session.close()
            self.session = None
            self.connected = False

    def close(self) -> None:
        self.disconnect()
        self._tmp.cleanup()

    # ------------------------------------------------------------------
    # Envio
    # ------------------------------------------------------------------
    def _render_live_frame(self):
        """Genera el cuadro actual de los modos vivos (temps / overlay).

        El render se cachea segun display.refresh_interval_ms: el cuadro se
        reenvia cada intervalo, pero solo se vuelve a pintar cuando toca.
        """
        now = time.monotonic()
        try:
            refresh = max(0.2, float(self.config["display"].get(
                "refresh_interval_ms", 1000)) / 1000.0)
        except (TypeError, ValueError):
            refresh = 1.0
        if self._live_cache is not None and (now - self._live_cache_time) < refresh:
            return self._live_cache

        dashboard_cfg = self.config.get("dashboard", {}) or {}
        unit = dashboard_cfg.get("temperature_unit", "celsius")
        clock_format = dashboard_cfg.get("time_format", "24h")

        try:
            if self.mode == "temps":
                image = dashboard.render_temps_card(unit=unit,
                                                   time_format=clock_format)
                png = self._tmpdir / "card.png"
                image.save(png)
                self._write_preview(png)
                jpeg = self._tmpdir / "card.jpg"
                # Se envia rotada: el panel lo gira y asi la tarjeta se ve
                # derecha en el LCD.
                imaging.convert_image(png, jpeg, self.rotate,
                                      quality_key=str(self._source()))
                result = (prepare_packets(jpeg.read_bytes()), b"")
            elif self.mode == "overlay":
                # Se compone en orientacion LCD (imagen y barra derechas)
                # y el frame completo se rota al enviarlo.
                base = self._base_image or dashboard.load_base_image(
                    self._source(), 0)
                image = dashboard.overlay_temps(base, unit=unit)
                png = self._tmpdir / "overlay.png"
                image.save(png)
                self._write_preview(png)
                jpeg = self._tmpdir / "overlay.jpg"
                imaging.convert_image(png, jpeg, self.rotate,
                                      quality_key=str(self._source()))
                result = (prepare_packets(jpeg.read_bytes()), b"")
            else:
                return None
        except Exception as exc:
            # Un contenido que no se puede preparar no debe tumbar el
            # servicio: se avisa y se sigue con el ultimo cuadro valido.
            self.content_error = str(exc)
            self.log(f"Error preparando el cuadro: {exc}", "warn")
            if self._live_cache is not None:
                return self._live_cache
            return None

        self._live_cache = result
        self._live_cache_time = now
        return result

    def _begin_cycle(self) -> bool:
        """Envia el paquete de sesion: mantiene viva la pantalla."""
        if not self.session or not self.session.is_open:
            return False
        try:
            self.session.send_init(self.brightness)
            return True
        except OSError as exc:
            self.last_error = f"Error enviando la sesion: {exc}"
            self.disconnect()
            return False

    def _send_packets(self, packets: list[bytes], ack_timeout: float) -> bool:
        if not self.session or not self.session.is_open:
            return False
        try:
            return self.session.send(packets, send_init=False,
                                     ack_timeout=ack_timeout,
                                     brightness=self.brightness)
        except OSError as exc:
            self.last_error = f"Error de escritura: {exc}"
            self.disconnect()
            return False

    def send_cycle(self) -> bool:
        """Envia un ciclo completo (imagen estatica o todos los cuadros del GIF)."""
        with self._lock:
            if not self._begin_cycle():
                return False
            if self.mode in ("temps", "overlay"):
                live = self._render_live_frame()
                if live is None:
                    return False
                packets, _ = live
                ok = self._send_packets(packets, self.ack_timeout)
                self._record(ok)
                return ok

            if self.mode == "gif":
                if not self._frames:
                    self.prepare()
                if not self._frames:
                    return False
                # El ack se pide solo en el primer cuadro del ciclo: el
                # resto va sin timeout para no ralentizar la animacion.
                acked = False
                for index, (packets, delay) in enumerate(self._frames):
                    timeout = self.ack_timeout if index == 0 else 0.0
                    frame_ok = self._send_packets(packets, timeout)
                    if index == 0:
                        acked = frame_ok
                    self._record(frame_ok, con_ack=(index == 0))
                    time.sleep(delay)
                return acked

            if not self._static_packets:
                self.prepare()
            if not self._static_packets:
                return False
            ok = self._send_packets(self._static_packets, self.ack_timeout)
            self._record(ok)
            return ok

    def _record(self, ok: bool, con_ack: bool = True) -> None:
        self.frames_sent += 1
        if not con_ack:
            # Un cuadro enviado sin pedir ack no dice nada del estado de
            # la conexion: no debe pisar el ultimo ack real.
            return
        self.last_ack = ok
        if ok:
            self.last_ack_time = time.time()

    # ------------------------------------------------------------------
    # Bucle continuo
    # ------------------------------------------------------------------
    def run(self, stop_event: threading.Event) -> None:
        """Bucle principal: reconecta, envia y mantiene la pantalla viva."""
        retry_delay = max(0.5, self.config["refresh"]["retry_delay_ms"] / 1000.0)
        self.prepare()
        while not stop_event.is_set():
            if self.paused:
                stop_event.wait(0.5)
                continue
            if self._force_cycle.is_set():
                self._force_cycle.clear()
            if not self.connect():
                stop_event.wait(retry_delay)
                continue
            try:
                self.send_cycle()
            except Exception as exc:
                self.last_error = str(exc)
                self.log(f"Error en el ciclo de envio: {exc}", "error")
                self.disconnect()
            else:
                # Solo cuentan los ciclos que se enviaron de verdad.
                self.cycles += 1
            if self.mode == "gif":
                continue
            stop_event.wait(self.interval)

    def request_cycle(self) -> None:
        self._force_cycle.set()

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        if not paused:
            self._force_cycle.set()

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    def status(self) -> dict:
        from . import sensors

        temps = sensors.read_temps()
        if self.paused:
            state = "paused"
        elif self.connected:
            state = "running"
        else:
            state = "disconnected"
        return {
            "state": state,
            "connected": self.connected,
            "paused": self.paused,
            "init_node": str(self.init_node) if self.init_node else None,
            "bulk_node": str(self.bulk_node) if self.bulk_node else None,
            "mode": self.mode,
            "source": str(self._source()),
            "rotate": self.rotate,
            "brightness": self.brightness,
            "cycles": self.cycles,
            "frames_sent": self.frames_sent,
            "last_ack": self.last_ack,
            "last_error": self.last_error,
            "content_error": self.content_error,
            "uptime_s": round(time.time() - self.started_at, 1),
            "temps": temps,
            "preview": str(self.preview_path) if self.preview_path else None,
            "ffmpeg": imaging.ffmpeg_available(),
        }
