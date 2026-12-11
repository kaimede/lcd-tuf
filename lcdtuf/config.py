"""Carga y guardado de la configuracion TOML."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import tomllib
from pathlib import Path

DEFAULT_CONFIG_NAME = "config.toml"


class HexInt(int):
    """Entero que se escribe en TOML como 0x...."""


DEFAULTS: dict = {
    "device": {
        "vendor_id": HexInt(0x0B05),
        "product_id": HexInt(0x1C7B),
        "interface_init": 0,
        "interface_bulk": 1,
    },
    "source": {
        "path": "./screen.jpg",
        "rotate_degrees": 0,
    },
    "display": {
        "mode": "image",          # image | gif | temps | overlay
        "interval_ms": 2000,      # re-envio de imagen estatica
        "refresh_interval_ms": 1000,  # cada cuanto se vuelve a pintar
        "overlay_temps": False,   # barra de temperaturas sobre la imagen
        "raw": False,             # enviar el JPEG sin convertir
        "brightness": 100,        # brillo del panel (0-100), en el byte 4 del init
    },
    "dashboard": {
        "time_format": "24h",
        "temperature_unit": "celsius",
    },
    "refresh": {
        "ack_timeout_ms": 2000,
        "retry_delay_ms": 2000,
        "reload_check_interval_ms": 500,
    },
    "daemon": {
        "socket_path": "/run/lcd-tuf/control.sock",
        "preview_path": "/run/lcd-tuf/preview.png",
        "runtime_dir": "/run/lcd-tuf",
        "control_user": "",
    },
    "logging": {
        "level": "info",
        "color": True,
    },
}

MODES = ("image", "gif", "temps", "overlay")

# Claves que el daemon acepta. Lo que llega por el socket de control se
# valida contra esta lista: si no, un cliente podria escribir secciones
# nuevas en el TOML (inyeccion de tablas) o tocar claves que nadie espera.
TOP_LEVEL_SCALARS = ("basedir",)

KNOWN_SECTIONS: dict[str, tuple[str, ...]] = {
    "basedir": (),
    "device": ("vendor_id", "product_id", "interface_init", "interface_bulk"),
    "source": ("path", "rotate_degrees"),
    "display": ("mode", "interval_ms", "refresh_interval_ms", "overlay_temps",
                "raw", "brightness"),
    "dashboard": ("time_format", "temperature_unit"),
    "refresh": ("ack_timeout_ms", "retry_delay_ms",
                "reload_check_interval_ms"),
    "daemon": ("socket_path", "preview_path", "runtime_dir", "control_user"),
    "logging": ("level", "color"),
}


def portable_path(path: Path | str, base: Path | str) -> str:
    """Ruta relativa al directorio de la configuracion si se puede.

    Asi el TOML sigue siendo valido si el repositorio se mueve de sitio.
    """
    try:
        relative = os.path.relpath(str(path), str(base))
    except ValueError:
        return str(path)
    if relative.startswith(".."):
        return str(path)
    return relative if relative.startswith(".") else f"./{relative}"


def diff_config(old: dict, new: dict) -> dict:
    """Subconjunto de `new` con las claves cuyo valor ha cambiado.

    Se usa para enviar al daemon (o guardar en el TOML) solo lo que el
    usuario ha tocado. Enviar la configuracion entera pierde las
    ediciones que se hicieron a mano en el TOML.
    """
    result: dict = {}
    for key, value in new.items():
        before = old.get(key)
        if isinstance(value, dict) and isinstance(before, dict):
            sub = diff_config(before, value)
            if sub:
                result[key] = sub
        elif key not in old or value != before:
            result[key] = value
    return result


def validate_config_keys(payload: dict) -> list[str]:
    """Comprueba que el payload solo trae secciones y claves conocidas."""
    problems: list[str] = []
    if not isinstance(payload, dict):
        return ["La configuracion recibida no es un diccionario"]
    for section, value in payload.items():
        if section in TOP_LEVEL_SCALARS:
            if not isinstance(value, str):
                problems.append(f"{section} debe ser un texto")
            continue
        if section not in KNOWN_SECTIONS:
            problems.append(f"Seccion desconocida: {section}")
            continue
        if not isinstance(value, dict):
            # Una seccion que no es una tabla no se puede fusionar: dejaria
            # el TOML con una clave suelta en lugar de una tabla.
            problems.append(f"La seccion [{section}] no es una tabla")
            continue
        for key in value:
            if key not in KNOWN_SECTIONS[section]:
                problems.append(f"Clave desconocida en [{section}]: {key}")
    return problems


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def default_config() -> dict:
    import copy
    return copy.deepcopy(DEFAULTS)


def load_config(path: Path | str | None = None) -> dict:
    """Carga el TOML y lo combina con los valores por defecto."""
    config = default_config()
    if path is None:
        return config
    path = Path(path)
    if not path.exists():
        return config
    try:
        with path.open("rb") as fh:
            user = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"No se pudo leer {path}: {exc}") from exc
    merged = _deep_merge(config, user)
    # Los ids USB se guardan en hexadecimal (0b05, 1c7b) para que se lea bien.
    for key in ("vendor_id", "product_id"):
        value = merged["device"].get(key)
        if isinstance(value, int) and not isinstance(value, HexInt):
            merged["device"][key] = HexInt(value)
    return merged


def resolve_basedir(config: dict, config_path: Path | None = None) -> Path:
    """Directorio base de las rutas relativas, segun la clave basedir.

    Valores admitidos: cwd, config_dir, config_dir_real o una ruta absoluta.
    """
    basedir = str(config.get("basedir") or "config_dir").strip()
    lowered = basedir.lower()
    if lowered == "cwd":
        return Path.cwd()
    if lowered == "config_dir_real":
        return Path(config_path).resolve().parent if config_path else Path.cwd()
    if lowered == "config_dir":
        return Path(config_path).parent if config_path else Path.cwd()
    candidate = Path(basedir).expanduser()
    if candidate.is_absolute():
        return candidate
    return Path(config_path).parent if config_path else Path.cwd()


def resolve_source_path(config: dict, config_path: Path | None = None) -> Path:
    """Resuelve source.path usando basedir."""
    raw = Path(config["source"]["path"]).expanduser()
    if raw.is_absolute():
        return raw
    return (resolve_basedir(config, config_path) / raw).resolve()


def _fmt_scalar(value) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, HexInt):
        return f"0x{value:x}"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        return repr(value)
    return _fmt_string(str(value))


def _fmt_string(text: str) -> str:
    """Cadena TOML entre comillas, con los saltos de linea escapados.

    Sin escapar, una cadena con "\\n" inyecta cabeceras de tabla en el
    fichero y deja el TOML corrupto. Los demas caracteres de control se
    escapan tambien: el parser los rechaza y el TOML se quedaria roto.
    """
    salida: list[str] = []
    for char in text:
        if char == "\\":
            salida.append("\\\\")
        elif char == '"':
            salida.append('\\"')
        elif char == "\n":
            salida.append("\\n")
        elif char == "\r":
            salida.append("\\r")
        elif char == "\t":
            salida.append("\\t")
        elif ord(char) < 0x20 or ord(char) == 0x7F:
            salida.append(f"\\u{ord(char):04x}")
        else:
            salida.append(char)
    return '"' + "".join(salida) + '"'


def _fmt_key(key: str) -> str:
    """Clave TOML: sin comillas si es simple, entre comillas si no.

    Una clave con un punto crea una tabla anidada y una con un salto de
    linea rompe el fichero: por eso se entrecomilla todo lo que no sea
    [A-Za-z0-9_-].
    """
    text = str(key)
    if text and all(c.isascii() and (c.isalnum() or c in "-_") for c in text):
        return text
    return _fmt_string(text)


def _emit_table(data: dict, prefix: list[str], lines: list[str]) -> None:
    scalars = {k: v for k, v in data.items() if not isinstance(v, dict)}
    tables = {k: v for k, v in data.items() if isinstance(v, dict)}
    if prefix:
        lines.append("[" + ".".join(_fmt_key(p) for p in prefix) + "]")
    for key, value in scalars.items():
        lines.append(f"{_fmt_key(key)} = {_fmt_scalar(value)}")
    if scalars:
        lines.append("")
    for key, value in tables.items():
        _emit_table(value, prefix + [key], lines)


def dumps_toml(data: dict) -> str:
    """Serializa un dict plano de tablas a TOML (subconjunto soportado)."""
    lines: list[str] = []
    _emit_table(data, [], lines)
    return "\n".join(lines).rstrip() + "\n"


def _tomlkit_value(value):
    """Convierte un valor de Python en un item de tomlkit."""
    import tomlkit

    if isinstance(value, HexInt):
        item = tomlkit.integer(int(value))
        try:
            # tomlkit no expone la representacion hexadecimal de forma
            # publica, pero asi los ids USB se guardan como 0x0b05.
            item._raw = f"0x{value:x}"
        except (AttributeError, TypeError):
            pass
        return item
    return tomlkit.item(value)


def _tomlkit_update(doc, config: dict) -> None:
    """Actualiza en el documento solo las claves cuyo valor cambia.

    Asi se conservan los comentarios y el formato que el usuario haya puesto
    a mano (incluida la notacion hexadecimal de los ids USB).
    """
    for key, value in config.items():
        if isinstance(value, dict):
            table = doc.get(key)
            if not hasattr(table, "keys"):
                import tomlkit

                table = tomlkit.table()
                doc[key] = table
            for sub, sub_value in value.items():
                if sub not in table or table[sub] != sub_value:
                    table[sub] = _tomlkit_value(sub_value)
        elif key not in doc or doc[key] != value:
            doc[key] = _tomlkit_value(value)


def save_config(path: Path | str, config: dict) -> Path:
    """Guarda la configuracion conservando propietario, permisos y comentarios."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = ""
    if path.exists():
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            text = ""
    try:
        import tomlkit

        doc = tomlkit.parse(text) if text else tomlkit.document()
        _tomlkit_update(doc, config)
        content = tomlkit.dumps(doc)
    except ImportError:
        content = dumps_toml(config)
    except Exception:
        content = dumps_toml(config)

    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    try:
        stat = path.stat()
        os.chown(tmp, stat.st_uid, stat.st_gid)
        os.chmod(tmp, stat.st_mode & 0o777)
    except OSError:
        pass
    tmp.replace(path)
    return path


def validate_config(config: dict,
                    config_path: Path | str | None = None) -> list[str]:
    """Devuelve una lista de problemas detectados en la configuracion."""
    problems: list[str] = []
    mode = config["display"]["mode"]
    if mode not in MODES:
        problems.append(f"Modo desconocido: {mode} (valores: {', '.join(MODES)})")
    rotate = config["source"]["rotate_degrees"]
    if rotate not in (0, 90, 180, 270):
        problems.append(f"rotate_degrees invalido: {rotate} (usa 0, 90, 180 o 270)")
    if config["display"]["interval_ms"] < 50:
        problems.append("interval_ms debe ser >= 50")
    if config["refresh"]["ack_timeout_ms"] < 0:
        problems.append("ack_timeout_ms no puede ser negativo")
    brightness = config["display"].get("brightness", 100)
    if not isinstance(brightness, int) or not (0 <= brightness <= 100):
        problems.append(f"brightness invalido: {brightness} (usa 0-100)")
    dashboard = config.get("dashboard", {}) or {}
    time_format = str(dashboard.get("time_format", "24h")).lower()
    if time_format not in ("24h", "12h"):
        problems.append(f"time_format invalido: {time_format} (usa 24h o 12h)")
    unit = str(dashboard.get("temperature_unit", "celsius")).lower()
    if unit not in ("celsius", "fahrenheit"):
        problems.append(
            f"temperature_unit invalido: {unit} (usa celsius o fahrenheit)")
    # El modo y el fichero tienen que contar la misma historia: un GIF
    # enviado como imagen estatica no se anima, y una foto enviada como
    # GIF no tiene cuadros. Solo se avisa si el fichero existe de verdad:
    # sin la ruta del TOML no se puede saber que hay en esa ruta.
    if config_path is not None:
        try:
            source = resolve_source_path(config, config_path)
        except (OSError, ValueError):
            source = None
        if source is not None and source.exists():
            suffix = source.suffix.lower()
            if suffix == ".gif" and mode != "gif":
                problems.append('La fuente es un GIF: usa mode = "gif"')
            if suffix in (".png", ".jpg", ".jpeg") and mode == "gif":
                problems.append('La fuente no es un GIF: usa mode = "image"')
    return problems
