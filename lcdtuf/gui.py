"""Interfaz grafica GTK4 + Adwaita para el LCD del ASUS TUF.

La GUI es un panel de control del daemon: no abre /dev/hidraw directamente
(necesita root), si que le pide al daemon que cambie lo que se envia.
Si el daemon no esta corriendo, la GUI guarda la configuracion y muestra una
vista previa local.
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import copy
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from functools import partial
from pathlib import Path

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GdkPixbuf", "2.0")

from gi.repository import Adw, Gdk, GdkPixbuf, Gio, GLib, Gtk  # noqa: E402

from . import client as client_mod  # noqa: E402
from . import config as config_mod  # noqa: E402
from . import dashboard, imaging  # noqa: E402
from .client import ControlClient  # noqa: E402

APP_ID = "dev.luis.lcdtuf"
APP_ICON = "lcd-tuf"
SERVICE_NAME = "lcd-tuf.service"

MODE_LABELS = ["Imagen fija", "GIF animado", "Temperaturas", "Imagen + temperaturas"]
MODE_VALUES = ["image", "gif", "temps", "overlay"]

# Formato del reloj y unidad de temperatura de la tarjeta.
TIME_FORMAT_VALUES = ["24h", "12h"]
TIME_FORMAT_LABELS = ["24 horas", "12 horas"]
UNIT_VALUES = ["celsius", "fahrenheit"]
UNIT_LABELS = ["Celsius", "Fahrenheit"]
ROTATION_LABELS = ["0\u00b0", "90\u00b0", "180\u00b0", "270\u00b0"]
ROTATION_VALUES = [0, 90, 180, 270]

# Timeout del poll de estado: corto a proposito. El daemon va por un socket
# UNIX local, asi que 30 s solo tiene sentido para una transferencia grande.
# Con el daemon colgado, esa espera congelaria la ventana entera.
STATUS_TIMEOUT = client_mod.STATUS_TIMEOUT


def new_preview_dir() -> Path:
    """Directorio privado (0700) para la vista previa local.

    No se usa una ruta predecible en /tmp: otro usuario local puede crear
    antes ese nombre (o un symlink) y redirigir las escrituras.
    """
    return Path(tempfile.mkdtemp(prefix="lcd-tuf-preview-"))


def _mono_label(text: str = "") -> Gtk.Label:
    label = Gtk.Label(label=text)
    label.add_css_class("monospace")
    label.set_xalign(1.0)
    return label


class LcdWindow(Adw.ApplicationWindow):
    def __init__(self, application, config_path: Path):
        super().__init__(application=application)
        self.config_path = Path(config_path)
        self.config = config_mod.load_config(self.config_path)
        self.client = client_mod.client_for(self.config)
        self.daemon_online = False
        self.status: dict = {}
        self.service_unit = "lcd-tuf.service"
        self._animacion = None
        self._anim_iter = None
        self._anim_origen = None
        self._anim_timer = None
        self._preview_dir: Path | None = None
        self._preview_cache_key = None

        self.set_title("LCD TUF")
        self.set_default_size(460, 860)
        # Icono propio (assets/lcd-tuf.svg, instalado en el tema de iconos).
        self.set_icon_name(APP_ICON)

        self._build_ui()
        self._load_config_into_widgets()
        # Al cerrar la ventana se borra el directorio privado de la vista
        # previa: no se dejan ficheros en /tmp.
        self.connect("close-request", self._on_close_request)
        GLib.timeout_add_seconds(1, self._poll_status)

    # ------------------------------------------------------------------
    # Utilidades
    # ------------------------------------------------------------------
    def _socket_path(self) -> str:
        """Ruta del socket de control segun el TOML de ahora.

        El TOML se puede editar con la ventana abierta (por ejemplo tras un
        `lcd-tuf init`): por eso se relee del disco y, si no se puede leer,
        se usa la copia que hay en memoria.
        """
        config = self.config
        if self.config_path.exists():
            try:
                config = config_mod.load_config(self.config_path)
            except (OSError, ValueError):
                pass
        return client_mod.socket_path_from_config(config)

    def _ensure_client(self) -> ControlClient:
        """Cliente que apunta al socket actual.

        Si el `socket_path` del TOML ha cambiado, el cliente viejo se queda
        hablando con un socket que nadie escucha: se crea otro.
        """
        self.client = client_mod.client_for_path(self._socket_path(),
                                                 self.client)
        return self.client

    def _source_path(self) -> Path:
        return config_mod.resolve_source_path(self.config, self.config_path)

    # ------------------------------------------------------------------
    # Interfaz
    # ------------------------------------------------------------------
    def _build_ui(self) -> None:
        self.banner = Adw.Banner()
        self.banner.set_revealed(False)

        header = Adw.HeaderBar()
        window_title = Adw.WindowTitle(
            title="LCD TUF",
            subtitle="ASUS TUF Gaming LC III 360 ARGB",
        )
        header.set_title_widget(window_title)

        page = Adw.PreferencesPage()

        # --- Vista previa -------------------------------------------------
        preview_group = Adw.PreferencesGroup(title="Vista previa")
        self.preview = Gtk.Picture()
        self.preview.set_content_fit(Gtk.ContentFit.CONTAIN)
        self.preview.set_size_request(320, 320)
        self.preview.set_can_shrink(True)
        self.preview.set_alternative_text("Vista previa de la pantalla LCD")
        self.preview.set_tooltip_text("Lo que se envia al LCD ahora mismo")

        preview_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        preview_box.set_halign(Gtk.Align.CENTER)
        preview_box.append(self.preview)
        self.preview_caption = Gtk.Label(label="Sin vista previa")
        self.preview_caption.add_css_class("dim-label")
        self.preview_caption.set_wrap(True)
        self.preview_caption.set_justify(Gtk.Justification.CENTER)
        preview_box.append(self.preview_caption)
        preview_group.add(preview_box)
        page.add(preview_group)

        # --- Dispositivo --------------------------------------------------
        device_group = Adw.PreferencesGroup(title="Dispositivo")
        self.status_row = Adw.ActionRow(title="Estado")
        self.status_value = _mono_label("consultando...")
        self.status_row.add_suffix(self.status_value)
        device_group.add(self.status_row)

        self.nodes_row = Adw.ActionRow(title="Nodos hidraw")
        self.nodes_value = _mono_label("-")
        self.nodes_row.add_suffix(self.nodes_value)
        device_group.add(self.nodes_row)

        self.uptime_row = Adw.ActionRow(title="Envios / uptime")
        self.uptime_value = _mono_label("-")
        self.uptime_row.add_suffix(self.uptime_value)
        device_group.add(self.uptime_row)

        self.ack_row = Adw.ActionRow(title="Ultimo ack")
        self.ack_value = _mono_label("-")
        self.ack_row.add_suffix(self.ack_value)
        device_group.add(self.ack_row)
        page.add(device_group)

        # --- Contenido ----------------------------------------------------
        content_group = Adw.PreferencesGroup(title="Contenido")

        self.mode_row = Adw.ComboRow(title="Modo",
                                     model=Gtk.StringList.new(MODE_LABELS))
        self.mode_row.connect("notify::selected", self._on_widget_changed)
        content_group.add(self.mode_row)

        self.image_row = Adw.ActionRow(
            title="Imagen o GIF",
            subtitle=str(self._source_path()),
        )
        choose_button = Gtk.Button(label="Elegir...")
        choose_button.set_valign(Gtk.Align.CENTER)
        choose_button.connect("clicked", self._on_choose_file)
        self.image_row.add_suffix(choose_button)
        self.image_row.set_activatable_widget(choose_button)
        content_group.add(self.image_row)

        self.rotate_row = Adw.ComboRow(title="Rotacion",
                                       model=Gtk.StringList.new(ROTATION_LABELS))
        self.rotate_row.connect("notify::selected", self._on_widget_changed)
        content_group.add(self.rotate_row)

        # Como el reloj y las unidades: solo se podian cambiar a mano en el
        # TOML.
        self.clock_row = Adw.ComboRow(
            title="Formato del reloj",
            model=Gtk.StringList.new(TIME_FORMAT_LABELS))
        self.clock_row.connect("notify::selected", self._on_widget_changed)
        content_group.add(self.clock_row)

        self.unit_row = Adw.ComboRow(
            title="Temperaturas",
            model=Gtk.StringList.new(UNIT_LABELS))
        self.unit_row.connect("notify::selected", self._on_widget_changed)
        content_group.add(self.unit_row)

        self.interval_row = Adw.ActionRow(
            title="Intervalo de re-envio",
            subtitle="Segundos entre envios de la imagen fija",
        )
        self.interval_spin = Gtk.SpinButton.new_with_range(0.1, 120.0, 0.5)
        self.interval_spin.set_valign(Gtk.Align.CENTER)
        self.interval_spin.connect("value-changed", self._on_widget_changed)
        self.interval_row.add_suffix(self.interval_spin)
        content_group.add(self.interval_row)

        self.brightness_row = Adw.ActionRow(
            title="Brillo del panel",
            subtitle="Nivel de la luz del LCD (0-100)",
        )
        self.brightness_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 5)
        self.brightness_scale.set_valign(Gtk.Align.CENTER)
        self.brightness_scale.set_size_request(180, -1)
        self.brightness_scale.set_digits(0)
        self.brightness_scale.connect("value-changed", self._on_widget_changed)
        self.brightness_row.add_suffix(self.brightness_scale)
        self.brightness_row.set_activatable_widget(self.brightness_scale)
        content_group.add(self.brightness_row)

        self.overlay_row = Adw.ActionRow(
            title="Temperaturas encima",
            subtitle="Barra con CPU/GPU/NVMe sobre el GIF",
        )
        self.overlay_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.overlay_switch.connect("notify::active", self._on_widget_changed)
        self.overlay_row.add_suffix(self.overlay_switch)
        self.overlay_row.set_activatable_widget(self.overlay_switch)
        content_group.add(self.overlay_row)
        page.add(content_group)

        # --- Temperaturas -------------------------------------------------
        temp_group = Adw.PreferencesGroup(title="Temperaturas en vivo")
        self.temp_rows = {}
        for key, name in (("k10temp", "CPU"), ("amdgpu", "GPU"), ("nvme", "NVMe")):
            row = Adw.ActionRow(title=name)
            value = _mono_label("--")
            row.add_suffix(value)
            temp_group.add(row)
            self.temp_rows[key] = value
        page.add(temp_group)

        # --- Acciones -----------------------------------------------------
        action_group = Adw.PreferencesGroup(title="Acciones")

        self.apply_button = Gtk.Button(label="Aplicar ahora")
        self.apply_button.add_css_class("suggested-action")
        self.apply_button.set_halign(Gtk.Align.CENTER)
        self.apply_button.connect("clicked", self._on_apply)
        action_group.add(self.apply_button)

        self.pause_button = Gtk.Button(label="Pausar envio")
        self.pause_button.set_halign(Gtk.Align.CENTER)
        self.pause_button.connect("clicked", self._on_pause)
        action_group.add(self.pause_button)

        self.service_button = Gtk.Button(label="Iniciar servicio")
        self.service_button.set_halign(Gtk.Align.CENTER)
        self.service_button.connect("clicked", self._on_service)
        action_group.add(self.service_button)
        page.add(action_group)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(page)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.banner)
        content.append(toolbar)

        self.toasts = Adw.ToastOverlay()
        self.toasts.set_child(content)
        self.set_content(self.toasts)

    # ------------------------------------------------------------------
    # Configuracion <-> widgets
    # ------------------------------------------------------------------
    def _load_config_into_widgets(self) -> None:
        mode = self.config["display"]["mode"]
        if mode not in MODE_VALUES:
            mode = "image"
        self.mode_row.set_selected(MODE_VALUES.index(mode))
        rotate = int(self.config["source"]["rotate_degrees"])
        if rotate not in ROTATION_VALUES:
            rotate = 0
        self.rotate_row.set_selected(ROTATION_VALUES.index(rotate))
        self.interval_spin.set_value(
            max(0.1, min(120.0, self.config["display"]["interval_ms"] / 1000.0))
        )
        self.image_row.set_subtitle(str(self._source_path()))
        self.overlay_switch.set_active(
            bool(self.config["display"].get("overlay_temps")))
        self.brightness_scale.set_value(
            float(self.config["display"].get("brightness", 100)))
        clock = str(self.config.get("dashboard", {}).get("time_format", "24h"))
        if clock not in TIME_FORMAT_VALUES:
            clock = "24h"
        self.clock_row.set_selected(TIME_FORMAT_VALUES.index(clock))
        unit = str(self.config.get("dashboard", {}).get(
            "temperature_unit", "celsius"))
        if unit not in UNIT_VALUES:
            unit = "celsius"
        self.unit_row.set_selected(UNIT_VALUES.index(unit))
        self._update_mode_visibility()

    def _on_widget_changed(self, *args) -> None:
        self._update_mode_visibility()

    def _update_mode_visibility(self) -> None:
        mode = MODE_VALUES[self.mode_row.get_selected()]
        needs_image = mode in ("image", "gif", "overlay")
        self.image_row.set_sensitive(needs_image)
        self.interval_row.set_sensitive(mode in ("image", "overlay", "gif"))
        self.overlay_row.set_visible(mode == "gif")

    def _build_payload(self) -> dict:
        payload = copy.deepcopy(self.config)
        mode = MODE_VALUES[self.mode_row.get_selected()]
        payload["display"]["mode"] = mode
        payload["display"]["interval_ms"] = int(self.interval_spin.get_value() * 1000)
        payload["display"]["overlay_temps"] = self.overlay_switch.get_active()
        payload["display"]["brightness"] = int(self.brightness_scale.get_value())
        payload["source"]["rotate_degrees"] = ROTATION_VALUES[
            self.rotate_row.get_selected()
        ]
        payload.setdefault("dashboard", {})
        payload["dashboard"]["time_format"] = TIME_FORMAT_VALUES[
            self.clock_row.get_selected()
        ]
        payload["dashboard"]["temperature_unit"] = UNIT_VALUES[
            self.unit_row.get_selected()
        ]
        # La ruta se deja tal cual: solo cambia si el usuario elige otra
        # imagen en el selector (esa si es absoluta).
        return payload

    def _changed_payload(self) -> dict:
        """Solo las claves que el usuario ha cambiado.

        Enviar la configuracion entera pisaria las ediciones que el
        usuario hizo a mano en el TOML mientras la ventana estaba
        abierta.
        """
        return config_mod.diff_config(self.config, self._build_payload())

    # ------------------------------------------------------------------
    # Acciones
    # ------------------------------------------------------------------
    def _on_choose_file(self, button) -> None:
        dialog = Gtk.FileChooserNative(
            title="Elige una imagen o GIF",
            transient_for=self,
            action=Gtk.FileChooserAction.OPEN,
            accept_label="Usar",
            cancel_label="Cancelar",
        )
        file_filter = Gtk.FileFilter()
        file_filter.set_name("Imagenes y GIF")
        file_filter.add_pixbuf_formats()
        file_filter.add_mime_type("image/gif")
        dialog.set_filter(file_filter)
        dialog.connect("response", self._on_file_chosen)
        dialog.show()

    def _on_file_chosen(self, dialog, response) -> None:
        if response == Gtk.ResponseType.ACCEPT:
            gfile = dialog.get_file()
            if gfile is not None:
                path = gfile.get_path()
                if path:
                    # La ruta se guarda relativa al directorio del TOML si
                    # se puede: asi el repositorio se puede mover sin
                    # romper la configuracion.
                    base = Path(self.config_path).parent
                    portable = config_mod.portable_path(path, base)
                    self.config["source"]["path"] = portable
                    self.image_row.set_subtitle(portable)
                    # Si el fichero es un GIF se cambia el modo solo: si no,
                    # el daemon lo trataria como una imagen fija.
                    es_gif = path.lower().endswith(".gif")
                    modo = MODE_VALUES[self.mode_row.get_selected()]
                    if es_gif and modo != "gif":
                        self.mode_row.set_selected(MODE_VALUES.index("gif"))
                    elif not es_gif and modo == "gif":
                        self.mode_row.set_selected(MODE_VALUES.index("image"))
                    self._update_mode_visibility()
                    self._render_local_preview()
        dialog.destroy()

    def _on_apply(self, button) -> None:
        payload = self._build_payload()
        problems = config_mod.validate_config(payload, self.config_path)
        if problems:
            self._show_error("; ".join(problems))
            return
        # Al daemon solo viajan las claves tocadas: las demas se quedan
        # como el usuario las dejo en el TOML.
        cambios = self._changed_payload()
        if not cambios:
            self._toast("No hay cambios que aplicar")
            return
        if self.daemon_online:
            # La llamada al daemon no se hace en el hilo de GTK: si esta
            # atascado, la ventana se congelaria.
            self._ensure_client()
            client_mod.run_in_background(
                self.client,
                {"cmd": "apply", "config": cambios},
                partial(self._on_apply_result, cambios),
                deliver=GLib.idle_add,
                timeout=client_mod.APPLY_TIMEOUT,
            )
            return
        try:
            actual = config_mod.load_config(self.config_path)
        except (OSError, ValueError):
            actual = self.config
        merged = config_mod._deep_merge(actual, cambios)
        try:
            config_mod.save_config(self.config_path, merged)
        except OSError as exc:
            self._show_error(f"No se pudo guardar: {exc}")
            return
        self.config = merged
        self._toast("Guardado. El daemon esta detenido: no se envia nada.")
        self._render_local_preview()

    def _on_apply_result(self, cambios: dict, response) -> None:
        """Resultado del apply: llega al hilo de GTK."""
        if response is None:
            self.daemon_online = False
            self._show_error("El daemon se desconecto")
            self._update_status_widgets()
            return
        if not client_mod.response_ok(response):
            self._show_error(response.get("error", "Error desconocido"))
            return
        self.config = config_mod._deep_merge(self.config, cambios)
        self._toast("Cambios aplicados al LCD")
        self._render_local_preview()

    def _on_pause(self, button) -> None:
        if not self.daemon_online:
            self._toast("El daemon no esta corriendo")
            return
        paused = bool(self.status.get("paused"))
        self._ensure_client()
        client_mod.run_in_background(
            self.client,
            {"cmd": "resume" if paused else "pause"},
            partial(self._on_pause_result, paused),
            deliver=GLib.idle_add,
            timeout=STATUS_TIMEOUT,
        )

    def _on_pause_result(self, paused: bool, response) -> None:
        """Resultado del pause/resume: llega al hilo de GTK."""
        if response is None:
            self.daemon_online = False
            self._show_error("El daemon se desconecto")
            self._update_status_widgets()
            return
        if not client_mod.response_ok(response):
            self._show_error(response.get("error", "Error desconocido"))
            return
        self._toast("Envio reanudado" if paused else "Envio pausado")

    def _on_service(self, button) -> None:
        action = "stop" if self.daemon_online else "start"
        self._toast(f"Ejecutando systemctl {action} (pide contrasena)...")
        threading.Thread(target=self._run_service, args=(action,), daemon=True).start()

    def _run_service(self, action: str) -> None:
        try:
            result = subprocess.run(
                ["pkexec", "systemctl", action, SERVICE_NAME],
                capture_output=True, text=True, timeout=90,
            )
            ok = result.returncode == 0
            message = (result.stderr or result.stdout or "").strip()
        except Exception as exc:
            ok, message = False, str(exc)
        GLib.idle_add(self._on_service_result, action, ok, message)

    def _on_service_result(self, action, ok, message) -> bool:
        if ok:
            self._toast(f"Servicio {action}: listo")
        else:
            self._show_error(f"systemctl {action} fallo: {message[:200]}")
        return False

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------
    def _poll_status(self) -> bool:
        """Pide el estado al daemon sin bloquear el hilo de GTK.

        La peticion va en un hilo aparte y el resultado se entrega con
        `GLib.idle_add`: si el daemon esta vivo pero atascado, la ventana
        sigue respondiendo.
        """
        self._ensure_client()
        client_mod.run_in_background(
            self.client,
            {"cmd": "status"},
            self._on_status_result,
            deliver=GLib.idle_add,
            timeout=STATUS_TIMEOUT,
        )
        return GLib.SOURCE_CONTINUE

    def _on_status_result(self, response) -> bool:
        """Resultado del poll: llega al hilo de GTK."""
        if response is None or not client_mod.response_ok(response):
            # El daemon no esta, o contesta con un error: no esta disponible.
            self.daemon_online = False
            self.status = {}
        else:
            self.daemon_online = True
            self.status = response.get("status", {}) or {}
        self._update_status_widgets()
        return False

    def _update_status_widgets(self) -> None:
        if not self.daemon_online:
            self.status_value.set_text("daemon detenido")
            self.nodes_value.set_text("-")
            self.uptime_value.set_text("-")
            self.ack_value.set_text("-")
            self.pause_button.set_label("Pausar envio")
            self.pause_button.set_sensitive(False)
            self.service_button.set_label("Iniciar servicio")
            self.service_button.remove_css_class("destructive-action")
            self.banner.set_revealed(False)
            self._render_local_preview()
            return

        status = self.status
        state = status.get("state", "?")
        self.status_value.set_text(state)
        self.nodes_value.set_text(
            f"{Path(str(status.get('init_node') or '-')).name} / "
            f"{Path(str(status.get('bulk_node') or '-')).name}"
        )
        self.uptime_value.set_text(
            f"{status.get('frames_sent', 0)} envios - "
            f"{int(status.get('uptime_s', 0) // 60)} min"
        )
        ack = status.get("last_ack")
        self.ack_value.set_text("recibido" if ack else ("sin ack" if ack is not None else "-"))

        paused = bool(status.get("paused"))
        self.pause_button.set_label("Reanudar envio" if paused else "Pausar envio")
        self.pause_button.set_sensitive(True)
        self.service_button.set_label("Detener servicio")
        self.service_button.add_css_class("destructive-action")

        temps = status.get("temps") or {}
        for key, label in self.temp_rows.items():
            value = temps.get(key)
            label.set_text(f"{value}\u00b0C" if value is not None else "--")

        error = status.get("last_error")
        if error:
            self.banner.set_title(f"Error del daemon: {error}")
            self.banner.set_revealed(True)
        else:
            self.banner.set_revealed(False)

        self._refresh_preview_from_status()

    # ------------------------------------------------------------------
    # Vista previa
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Animacion del GIF en la vista previa
    # ------------------------------------------------------------------
    def _start_gif_animation(self, path: Path) -> bool:
        """Anima el GIF original en la vista previa.

        El daemon solo escribe un cuadro estatico del GIF, asi que para
        ver la animacion se decodifica el fichero original con GdkPixbuf.
        """
        self._stop_gif_animation()
        try:
            animacion = GdkPixbuf.PixbufAnimation.new_from_file(str(path))
            iterador = animacion.get_iter()
        except Exception as exc:
            print(f"No se pudo abrir el GIF para la vista previa: {exc}",
                  file=sys.stderr, flush=True)
            return False
        self._animacion = animacion
        self._anim_iter = iterador
        self._anim_origen = str(path)
        self._anim_timer = GLib.timeout_add(50, self._avanzar_gif)
        self._avanzar_gif()
        return True

    def _stop_gif_animation(self) -> None:
        if getattr(self, "_anim_timer", None) is not None:
            GLib.source_remove(self._anim_timer)
            self._anim_timer = None
        self._animacion = None
        self._anim_iter = None
        self._anim_origen = None

    def _avanzar_gif(self) -> bool:
        if getattr(self, "_anim_iter", None) is None:
            return GLib.SOURCE_REMOVE
        try:
            ahora = time.time()
            marca = GLib.TimeVal()
            marca.tv_sec = int(ahora)
            marca.tv_usec = int((ahora % 1) * 1000000)
            self._anim_iter.advance(marca)
            pixbuf = self._anim_iter.get_pixbuf()
            # El LCD estira a 320x320: se hace lo mismo aqui para que la
            # vista previa se parezca a lo que sale por pantalla.
            if pixbuf.get_width() != 320 or pixbuf.get_height() != 320:
                pixbuf = pixbuf.scale_simple(320, 320,
                                             GdkPixbuf.InterpType.BILINEAR)
            # En GTK4 un GdkPixbuf no es un Gdk.Paintable: hay que
            # envolverlo en una textura.
            self.preview.set_paintable(Gdk.Texture.new_for_pixbuf(pixbuf))
        except Exception as exc:
            print(f"Error animando el GIF: {exc}", file=sys.stderr, flush=True)
            return GLib.SOURCE_REMOVE
        return GLib.SOURCE_CONTINUE

    def _preview_is_gif(self) -> bool:
        modo = MODE_VALUES[self.mode_row.get_selected()]
        return modo == "gif" and self._source_path().suffix.lower() == ".gif"

    def _refresh_preview_from_status(self) -> None:
        if self._preview_is_gif():
            ruta = self._source_path()
            if getattr(self, "_anim_origen", None) != str(ruta):
                if self._start_gif_animation(ruta):
                    self.preview_caption.set_text(
                        f"{ruta}\n(animacion del GIF original)")
                else:
                    # Si la animacion no arranca se cae al preview del
                    # daemon en vez de dejar la vista vacia.
                    self._anim_origen = None
            if getattr(self, "_anim_origen", None) is not None:
                return
        self._stop_gif_animation()
        preview = self.status.get("preview")
        if not preview:
            self._render_local_preview()
            return
        path = Path(preview)
        if not path.exists():
            self._render_local_preview()
            return
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return
        if mtime == getattr(self, "_preview_mtime", None):
            return
        self._preview_mtime = mtime
        self._set_texture(path)

    def _preview_dir_path(self) -> Path:
        """Directorio privado donde se escribe la vista previa local.

        Se crea una vez por sesion y se reutiliza: nunca se usa una ruta
        predecible en /tmp.
        """
        if self._preview_dir is None:
            self._preview_dir = new_preview_dir()
        return self._preview_dir

    def _preview_cache_key_for(self, mode: str):
        """Clave de cache de la vista previa, o None si no se puede cachear.

        Solo se cachean los modos que lanzan ffmpeg (imagen y GIF): la
        tarjeta de temperaturas y la superposicion se pintan con PIL y
        muestran los valores del momento.
        """
        if mode not in ("image", "gif"):
            return None
        source = self._source_path()
        try:
            mtime = source.stat().st_mtime
        except OSError:
            return None
        return (mode, str(source), mtime)

    def _render_local_preview(self) -> None:
        if self.daemon_online:
            return
        mode = MODE_VALUES[self.mode_row.get_selected()]
        if self._preview_is_gif():
            ruta = self._source_path()
            if getattr(self, "_anim_origen", None) == str(ruta):
                # La animacion ya esta en marcha: no se reabre el GIF cada
                # segundo (se hacia antes).
                return
            if self._start_gif_animation(ruta):
                self.preview_caption.set_text(
                    f"{ruta}\n(animacion del GIF original)")
                return
            self._anim_origen = None
        self._stop_gif_animation()
        tmp = self._preview_dir_path()
        clave = self._preview_cache_key_for(mode)
        if clave is not None and clave == self._preview_cache_key:
            # El origen no ha cambiado: no se vuelve a generar la vista
            # previa (ni a lanzar otro ffmpeg).
            target = tmp / self._preview_name(mode)
            if target.exists():
                self._set_texture(target)
                return
        try:
            if mode == "temps":
                image = dashboard.render_temps_card()
                target = tmp / "card.png"
                image.save(target)
            elif mode == "overlay":
                base = dashboard.load_base_image(self._source_path())
                image = dashboard.overlay_temps(base)
                target = tmp / "overlay.png"
                image.save(target)
            else:
                source = self._source_path()
                if not source.exists():
                    self.preview_caption.set_text(f"No existe: {source}")
                    return
                target = tmp / "preview.png"
                if mode == "gif":
                    frames = imaging.extract_gif_frames(source, tmp)
                    if frames:
                        target = tmp / "preview.png"
                else:
                    imaging.convert_image(source, tmp / "preview.jpg")
                    from PIL import Image

                    with Image.open(tmp / "preview.jpg") as im:
                        im.convert("RGB").save(target)
            self._set_texture(target)
            self._preview_cache_key = clave
        except Exception as exc:
            self.preview_caption.set_text(f"Vista previa no disponible: {exc}")

    def _preview_name(self, mode: str) -> str:
        """Nombre del fichero de la vista previa segun el modo."""
        if mode == "temps":
            return "card.png"
        if mode == "overlay":
            return "overlay.png"
        return "preview.png"

    def _on_close_request(self, *_args) -> bool:
        """Al cerrar la ventana se borra el directorio de la vista previa."""
        self._cleanup_preview_dir()
        return False

    def _cleanup_preview_dir(self) -> None:
        if self._preview_dir is None:
            return
        shutil.rmtree(self._preview_dir, ignore_errors=True)
        self._preview_dir = None

    def _set_texture(self, path: Path) -> None:
        try:
            texture = Gdk.Texture.new_from_filename(str(path))
        except Exception:
            return
        self.preview.set_paintable(texture)
        self.preview_caption.set_text(str(path))

    # ------------------------------------------------------------------
    # Avisos
    # ------------------------------------------------------------------
    def _toast(self, message: str) -> None:
        self.toasts.add_toast(Adw.Toast.new(message))

    def _show_error(self, message: str) -> None:
        self.banner.set_title(message)
        self.banner.set_revealed(True)
        self.toasts.add_toast(Adw.Toast.new(message))


class LcdApplication(Adw.Application):
    def __init__(self, config_path: Path):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.FLAGS_NONE)
        self.config_path = Path(config_path)
        # El icono NO se pone aqui: Adw.Application no tiene set_icon_name
        # (ni la propiedad icon-name), asi que la llamada reventaba al
        # arrancar la GUI. El icono lo pone la ventana, y el lanzador del
        # menu lo trae en su Icon=.

    def do_activate(self) -> None:
        window = LcdWindow(self, self.config_path)
        window.present()


def run_gui(config_path: Path | str | None = None) -> int:
    if config_path is None:
        from .cli import find_config

        config_path = find_config()
    try:
        # Un TOML que no parsea no debe dejar la ventana sin abrir con un
        # traceback: se dice que pasa y donde.
        config_mod.load_config(Path(config_path))
    except ValueError as exc:
        print(f"Error de configuracion: {exc}", file=sys.stderr)
        print(f"Revisa el fichero {config_path}", file=sys.stderr)
        return 2
    app = LcdApplication(Path(config_path))
    return app.run([sys.argv[0]])


if __name__ == "__main__":
    sys.exit(run_gui())
