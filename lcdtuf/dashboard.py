"""Renderizado de la tarjeta de temperaturas y de la superposicion.

Usa Pillow (no ffmpeg) para componer; el JPEG final lo produce el encoder
compatible (ver imaging.convert_image).
"""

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
        "chip_value": mk(bold, 30) if bold else ImageFont.load_default(),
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
        cpu_usage = sensors.read_cpu_usage()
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

    center_text(22, "MONITOR", fonts["label"], MUTED)
    right_text(22, clock, fonts["chip"], ACCENT_CLK)

    center_text(92, "CPU", fonts["medium"], ACCENT_CPU)
    center_text(150, _fmt_temp(cpu, unit), fonts["big"], FG)

    draw.line([(24, 196), (size - 24, 196)], fill=(46, 52, 62), width=2)

    chips = [
        ("GPU", _fmt_temp(gpu, unit), ACCENT_GPU, 78),
        ("NVME", _fmt_temp(nvme, unit), ACCENT_NVME, 158),
        ("RAM", _fmt_percent((memory[0] / memory[1] * 100) if memory else None),
         ACCENT_MEM, 238),
        ("LOAD", _fmt_percent(cpu_usage), ACCENT_CLK, 318),
    ]
    for label, value, color, cx in chips:
        box = draw.textbbox((0, 0), label, font=fonts["chip"])
        w = box[2] - box[0]
        draw.text((cx - w // 2, 208), label, font=fonts["chip"], fill=MUTED)
        box = draw.textbbox((0, 0), value, font=fonts["chip_value"])
        w = box[2] - box[0]
        draw.text((cx - w // 2, 228), value, font=fonts["chip_value"], fill=color)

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
        cpu_usage = sensors.read_cpu_usage()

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

    box = draw.textbbox((0, 0), text, font=fonts["chip"])
    th = box[3] - box[1]
    pad_x = 12
    pad_y = 6
    bar_bottom = 320 - 8
    bar_top = bar_bottom - th - 2 * pad_y
    draw.rounded_rectangle(
        [pad_x - 8, bar_top, 320 - pad_x + 8, bar_bottom],
        radius=10,
        fill=(0, 0, 0, 165),
    )
    draw.text((pad_x, bar_top + pad_y - box[1]), text, font=fonts["chip"],
              fill=(255, 255, 255, 255))
    return Image.alpha_composite(base, overlay).convert("RGB")


def load_base_image(path: Path):
    """Abre una imagen de base y la normaliza a 320x320 RGB."""
    Image, _, _ = _load_pil()
    with Image.open(path) as im:
        return im.convert("RGB").resize((320, 320), Image.LANCZOS)
