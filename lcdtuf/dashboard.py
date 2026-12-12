"""Renderizado de la tarjeta de temperaturas y de la superposicion.

Usa Pillow (no ffmpeg) para componer; el JPEG final lo produce el encoder
compatible (ver imaging.convert_image).
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

from pathlib import Path

from . import sensors

BG = (14, 16, 21)
FG = (255, 255, 255)
MUTED = (150, 160, 175)
ACCENT_CPU = (255, 170, 40)
ACCENT_GPU = (255, 110, 110)
ACCENT_NVME = (120, 210, 255)
ACCENT_MEM = (150, 220, 150)
ACCENT_CLK = (190, 170, 255)

FONT_CANDIDATES_BOLD = [
    "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/TTF/DejaVuSans-BoldOblique.ttf",
    "/usr/share/fonts/Adwaita/AdwaitaSans-Bold.ttf",
    "/usr/share/fonts/NotoSans-Bold.ttf",
]
FONT_CANDIDATES_REGULAR = [
    "/usr/share/fonts/TTF/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf",
    "/usr/share/fonts/NotoSans-Regular.ttf",
]


def _find_font(candidates: list[str]) -> str | None:
    for candidate in candidates:
        if Path(candidate).exists():
            return candidate
    return None


def _load_pil():
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError as exc:  # pragma: no cover - depende del entorno
        raise RuntimeError(
            "Se requiere Pillow para el dashboard (pip install pillow)"
        ) from exc
    return Image, ImageDraw, ImageFont


def _font_at(size: int, bold: bool = True):
    """Carga una fuente del tamaño indicado (para ajustar textos largos)."""
    _, _, ImageFont = _load_pil()
    path = _find_font(FONT_CANDIDATES_BOLD if bold else FONT_CANDIDATES_REGULAR)
    if path:
        return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def _fonts():
    Image, ImageDraw, ImageFont = _load_pil()
    bold = _find_font(FONT_CANDIDATES_BOLD)
    regular = _find_font(FONT_CANDIDATES_REGULAR)
    mk = ImageFont.truetype
    return {
        "title": mk(bold, 26) if bold else ImageFont.load_default(),
        "label": mk(bold, 17) if bold else ImageFont.load_default(),
        "big": mk(bold, 62) if bold else ImageFont.load_default(),
        "medium": mk(bold, 36) if bold else ImageFont.load_default(),
        "chip": mk(regular, 15) if regular else ImageFont.load_default(),
        "chip_value": mk(bold, 26) if bold else ImageFont.load_default(),
    }


def _to_fahrenheit(value: int) -> int:
    return round(value * 9 / 5 + 32)


def _fmt_temp(value, unit: str = "celsius") -> str:
    if value is None:
        return "--\u00b0"
    if str(unit).lower() in ("f", "fahrenheit"):
        return f"{_to_fahrenheit(value)}\u00b0F"
    return f"{value}\u00b0C"


def _fmt_temp_short(value, unit: str = "celsius") -> str:
    if value is None:
        return "--\u00b0"
    if str(unit).lower() in ("f", "fahrenheit"):
        return f"{_to_fahrenheit(value)}\u00b0"
    return f"{value}\u00b0"


def _fmt_percent(value) -> str:
    return f"{value:.0f}%" if value is not None else "--%"


# Muestreador propio de la tarjeta: separado del global para que
# el estado y la tarjeta no se pisen las muestras.
_cpu_sampler = sensors.CpuSampler()


def render_temps_card(size: int = 320, extra: dict | None = None,
                       unit: str = "celsius", time_format: str = "24h") -> "object":
    """Tarjeta 320x320 con CPU/GPU/NVMe, uso de CPU, memoria y hora."""
    Image, ImageDraw, ImageFont = _load_pil()
    fonts = _fonts()
    extra = extra or {}

    temps = sensors.read_temps()
    cpu = temps.get("k10temp") or temps.get("coretemp") or temps.get("cpu_thermal")
    gpu = temps.get("amdgpu") or temps.get("nvidia")
    nvme = temps.get("nvme")
    cpu_usage = extra.get("cpu_usage")
    if cpu_usage is None:
        cpu_usage = _cpu_sampler.read()
    memory = extra.get("memory")
    if memory is None:
        memory = sensors.read_memory()
    clock = extra.get("clock") or sensors.read_clock(time_format)

    img = Image.new("RGB", (size, size), BG)
    draw = ImageDraw.Draw(img)

    def center_text(y, text, font, fill):
        box = draw.textbbox((0, 0), text, font=font)
        w = box[2] - box[0]
        h = box[3] - box[1]
        draw.text(((size - w) // 2, y - h // 2), text, font=font, fill=fill)

    def right_text(y, text, font, fill):
        box = draw.textbbox((0, 0), text, font=font)
        w = box[2] - box[0]
        h = box[3] - box[1]
        draw.text((size - 18 - w, y - h // 2), text, font=font, fill=fill)

    center_text(20, "MONITOR", fonts["label"], MUTED)
    right_text(20, clock, fonts["chip"], ACCENT_CLK)

    center_text(82, "CPU", fonts["medium"], ACCENT_CPU)
    center_text(138, _fmt_temp(cpu, unit), fonts["big"], FG)

    draw.line([(24, 186), (size - 24, 186)], fill=(46, 52, 62), width=2)

    # Cuadricula 2x2: label encima, valor debajo. Las columnas van a 80 y 240
    # para que ningun texto se salga de los 320 px ni se solape con el vecino.
    chips = [
        ("GPU", _fmt_temp(gpu, unit), ACCENT_GPU, 80, 200, 218),
        ("NVME", _fmt_temp(nvme, unit), ACCENT_NVME, 240, 200, 218),
        ("RAM", _fmt_percent((memory[0] / memory[1] * 100) if memory else None),
         ACCENT_MEM, 80, 252, 270),
        ("LOAD", _fmt_percent(cpu_usage), ACCENT_CLK, 240, 252, 270),
    ]
    for label, value, color, cx, label_y, value_y in chips:
        box = draw.textbbox((0, 0), label, font=fonts["chip"])
        w = box[2] - box[0]
        draw.text((cx - w // 2, label_y), label, font=fonts["chip"], fill=MUTED)
        box = draw.textbbox((0, 0), value, font=fonts["chip_value"])
        w = box[2] - box[0]
        draw.text((cx - w // 2, value_y), value, font=fonts["chip_value"], fill=color)

    return img


def overlay_temps(base_image, extra: dict | None = None,
                 unit: str = "celsius") -> "object":
    """Superpone una barra con las temperaturas sobre la imagen base."""
    Image, ImageDraw, ImageFont = _load_pil()
    fonts = _fonts()
    extra = extra or {}

    temps = sensors.read_temps()
    cpu = temps.get("k10temp") or temps.get("coretemp") or temps.get("cpu_thermal")
    gpu = temps.get("amdgpu") or temps.get("nvidia")
    nvme = temps.get("nvme")
    cpu_usage = extra.get("cpu_usage")
    if cpu_usage is None:
        cpu_usage = _cpu_sampler.read()

    parts = [
        f"CPU {_fmt_temp_short(cpu, unit)}",
        f"GPU {_fmt_temp_short(gpu, unit)}",
        f"NVMe {_fmt_temp_short(nvme, unit)}",
    ]
    if cpu_usage is not None:
        parts.append(f"LOAD {_fmt_percent(cpu_usage)}")
    text = "   ".join(parts)

    base = base_image.convert("RGBA").resize((320, 320), Image.LANCZOS)
    overlay = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    pad_x = 12
    pad_y = 6
    available = 320 - 2 * pad_x

    # El texto se ajusta al ancho disponible: con valores grandes (NVMe a
    # 104 grados o la carga al 100%) no cabia y se salia de la pantalla.
    font = fonts["chip"]
    size = 18
    while size > 11:
        font = _font_at(size, bold=False)
        box = draw.textbbox((0, 0), text, font=font)
        if (box[2] - box[0]) <= available:
            break
        size -= 1
    box = draw.textbbox((0, 0), text, font=font)
    tw = box[2] - box[0]
    th = box[3] - box[1]

    bar_bottom = 320 - 8
    bar_top = bar_bottom - th - 2 * pad_y
    draw.rounded_rectangle(
        [pad_x - 8, bar_top, 320 - pad_x + 8, bar_bottom],
        radius=10,
        fill=(0, 0, 0, 165),
    )
    draw.text(((320 - tw) // 2, bar_top + pad_y - box[1]), text, font=font,
              fill=(255, 255, 255, 255))
    return Image.alpha_composite(base, overlay).convert("RGB")


def load_base_image(path: Path, rotate_degrees: int = 0):
    """Abre una imagen de base, la rota y la normaliza a 320x320 RGB.

    La rotacion se aplica aqui (y no al frame final) para que la barra de
    temperaturas se queda siempre derecha y abajo.
    """
    Image, _, _ = _load_pil()
    with Image.open(path) as im:
        im = im.convert("RGB")
        if rotate_degrees:
            im = im.rotate(-rotate_degrees, expand=True)
        return im.resize((320, 320), Image.LANCZOS)
