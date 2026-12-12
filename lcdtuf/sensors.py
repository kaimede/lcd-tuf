"""Lectura de sensores y metricas del sistema (solo /proc y /sys)."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

HWMON_DIR = Path("/sys/class/hwmon")
NVIDIA_DIR = Path("/proc/driver/nvidia/gpu")


def _read_label(hw_dir: Path, input_file: Path) -> str:
    """Etiqueta de un sensor (temp1_label, temp2_label...)."""
    try:
        nombre = input_file.name.replace("_input", "_label")
        etiqueta = (hw_dir / nombre).read_text().strip()
    except OSError:
        return ""
    return etiqueta


def _read_nvidia_temps() -> dict[str, int]:
    """Temperatura de la GPU NVIDIA, en grados Celsius.

    Los drivers de NVIDIA no la publican por hwmon, asi que sin esto el
    campo de la GPU sale siempre vacio.
    """
    result: dict[str, int] = {}
    if not NVIDIA_DIR.exists():
        return result
    for fichero in sorted(NVIDIA_DIR.glob("*/temperature")):
        try:
            valor = int(fichero.read_text().strip())
        except (OSError, ValueError):
            continue
        result["nvidia"] = valor
    return result


def read_temps() -> dict[str, int]:
    """Temperaturas en grados Celsius por sensor (hwmon y NVIDIA).

    Se leen todos los sensores temp*_input de cada hwmon. Cada sensor
    aparece con su clave propia ("hwmon/etiqueta") y ademas con el
    nombre del hwmon ("k10temp"), que es como lo leian antes: asi el
    nombre no pisa a los sensores con etiqueta.
    """
    result: dict[str, int] = {}
    if HWMON_DIR.exists():
        for hw_dir in sorted(HWMON_DIR.glob("hwmon*")):
            try:
                name = (hw_dir / "name").read_text().strip()
            except OSError:
                name = ""
            for input_file in sorted(hw_dir.glob("temp*_input")):
                try:
                    value = int(input_file.read_text().strip()) // 1000
                except (OSError, ValueError):
                    continue
                etiqueta = _read_label(hw_dir, input_file)
                if etiqueta:
                    result[f"{name}/{etiqueta}"] = value
                result.setdefault(name, value)
    result.update(_read_nvidia_temps())
    return result


class CpuSampler:
    """Muestrea el uso de CPU entre dos llamadas.

    Cada consumidor usa su propia instancia: si compartieran la
    muestra anterior, dos llamadas intercaladas darian un porcentaje
    sin sentido.
    """

    def __init__(self):
        self._last: tuple[int, int] | None = None
        self._lock = threading.Lock()

    def read(self) -> float | None:
        totals = _read_cpu_totals()
        if totals is None:
            return None
        total, idle = totals
        with self._lock:
            previous = self._last
            self._last = (total, idle)
        if previous is None:
            return None
        d_total = total - previous[0]
        d_idle = idle - previous[1]
        if d_total <= 0:
            return None
        return max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0))


_default_sampler = CpuSampler()


def _read_cpu_totals() -> tuple[int, int] | None:
    """(total, idle) de /proc/stat, o None si no se puede leer."""
    try:
        with open("/proc/stat", "r", encoding="utf-8") as fh:
            parts = fh.readline().split()
    except OSError:
        return None
    if len(parts) < 5 or parts[0] != "cpu":
        return None
    try:
        values = [int(v) for v in parts[1:]]
    except ValueError:
        return None
    total = sum(values)
    idle = values[3] + (values[4] if len(values) > 4 else 0)
    return total, idle


def read_cpu_usage() -> float | None:
    """Porcentaje de uso de CPU entre dos muestras de /proc/stat."""
    return _default_sampler.read()


def read_memory() -> tuple[int, int] | None:
    """(bytes usados, bytes totales) segun /proc/meminfo."""
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            fields = {}
            for line in fh:
                key, _, rest = line.partition(":")
                fields[key.strip()] = int(rest.split()[0]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    total = fields.get("MemTotal")
    available = fields.get("MemAvailable")
    if total is None or available is None:
        return None
    return total - available, total


def read_uptime() -> float:
    try:
        with open("/proc/uptime", "r", encoding="utf-8") as fh:
            return float(fh.readline().split()[0])
    except (OSError, ValueError, IndexError):
        return 0.0


def read_loadavg() -> tuple[float, float, float] | None:
    try:
        return os.getloadavg()
    except OSError:
        return None


def read_clock(time_format: str = "24h") -> str:
    """Reloj del panel.

    El AM/PM se calcula aqui y no con %p: al inicializar GTK el proceso
    cambia de locale (es_CL en esta maquina) y ahi %p sale vacio, asi que
    el reloj se quedaba sin AM/PM.
    """
    if str(time_format).lower() in ("12h", "12"):
        ahora = time.localtime()
        hora = ahora.tm_hour % 12 or 12
        sufijo = "AM" if ahora.tm_hour < 12 else "PM"
        return f"{hora:02d}:{ahora.tm_min:02d}:{ahora.tm_sec:02d} {sufijo}"
    return time.strftime("%H:%M:%S")
