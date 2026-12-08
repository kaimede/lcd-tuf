"""Carga y guardado de la configuracion TOML."""

from __future__ import annotations

import os
import tomllib
from pathlib import Path

DEFAULT_CONFIG_NAME = "config.toml"


class HexInt(int):
    """Entero que se escribe en TOML como 0x...."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later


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
    text = str(value)
    text = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def _emit_table(data: dict, prefix: str, lines: list[str]) -> None:
    scalars = {k: v for k, v in data.items() if not isinstance(v, dict)}
    tables = {k: v for k, v in data.items() if isinstance(v, dict)}
    if prefix:
        lines.append(f"[{prefix}]")
    for key, value in scalars.items():
        lines.append(f"{key} = {_fmt_scalar(value)}")
    if scalars:
        lines.append("")
    for key, value in tables.items():
        name = f"{prefix}.{key}" if prefix else key
        _emit_table(value, name, lines)


def dumps_toml(data: dict) -> str:
    """Serializa un dict plano de tablas a TOML (subconjunto soportado)."""
    lines: list[str] = []
    _emit_table(data, "", lines)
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


def validate_config(config: dict) -> list[str]:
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
    return problems
