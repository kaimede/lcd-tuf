"""Lectura de sensores y metricas del sistema (solo /proc y /sys)."""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import time
from pathlib import Path

HWMON_DIR = Path("/sys/class/hwmon")


def read_temps() -> dict[str, int]:
    """Temperaturas en grados Celsius por sensor hwmon (temp1_input).

    Claves tipicas: k10temp (CPU AMD), amdgpu (GPU), nvme (disco), coretemp.
    """
    result: dict[str, int] = {}
    if not HWMON_DIR.exists():
        return result
    for hw_dir in sorted(HWMON_DIR.glob("hwmon*")):
        name_file = hw_dir / "name"
        if not name_file.exists():
            continue
        try:
            name = name_file.read_text().strip()
        except OSError:
            continue
        input_file = hw_dir / "temp1_input"
        if not input_file.exists():
            continue
        try:
            value = int(input_file.read_text().strip()) // 1000
        except (OSError, ValueError):
            continue
        result[name] = value
    return result


def read_cpu_usage() -> float | None:
    """Porcentaje de uso de CPU entre dos muestras de /proc/stat."""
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
    return _cpu_usage_sample(total, idle)


_cpu_last: tuple[int, int] | None = None


def _cpu_usage_sample(total: int, idle: int) -> float | None:
    global _cpu_last
    previous = _cpu_last
    _cpu_last = (total, idle)
    if previous is None:
        return None
    d_total = total - previous[0]
    d_idle = idle - previous[1]
    if d_total <= 0:
        return None
    return max(0.0, min(100.0, (1.0 - d_idle / d_total) * 100.0))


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
    if str(time_format).lower() in ("12h", "12"):
        return time.strftime("%I:%M:%S %p")
    return time.strftime("%H:%M:%S")
