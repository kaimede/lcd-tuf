"""Verificacion de un GIF para el LCD del TUF.

Comprueba lo que el panel impone de verdad: que la fuente sea cuadrada (si
no, `scale=320:320` la deforma), que los delays esten dentro del rango que
acepta el firmware y que cada cuadro convertido en JPEG quepa en los 39
chunks del LCD.
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from . import dashboard, imaging
from .protocol import MAX_CHUNKS, PAYLOAD_LEN

MAX_BYTES = MAX_CHUNKS * PAYLOAD_LEN


class GifError(RuntimeError):
    """El GIF no se puede reproducir en el panel."""


def source_size(path: Path) -> tuple[int, int] | None:
    """Tamano de la fuente (ancho, alto) o None si no se puede averiguar."""
    path = Path(path)
    if imaging.FFPROBE:
        result = subprocess.run(
            [
                imaging.FFPROBE, "-v", "error", "-select_streams", "v:0",
                "-show_entries", "stream=width,height",
                "-of", "csv=p=0:s=x", str(path),
            ],
            capture_output=True,
            text=True,
            timeout=imaging.FFPROBE_TIMEOUT,
        )
        for line in result.stdout.strip().splitlines():
            partes = line.strip().split("x")
            if len(partes) == 2:
                try:
                    return int(partes[0]), int(partes[1])
                except ValueError:
                    return None
    try:
        from PIL import Image

        with Image.open(path) as im:
            return im.size
    except Exception:
        return None


def check_gif(path: Path, rotate_degrees: int = 180, overlay: bool = False,
              unit: str = "celsius") -> dict:
    """Verifica un GIF y devuelve un resumen.

    Lanza GifError si el GIF no se puede reproducir en el panel. Los avisos
    menores (fuente no cuadrada, ultimo cuadro repetido) van en "avisos".
    Con overlay=True se compone la barra de temperaturas como hace el daemon,
    que es el caso real de este proyecto.
    """
    path = Path(path)
    if not path.exists():
        raise GifError(f"No existe el GIF: {path}")

    tamano = source_size(path)
    avisos: list[str] = []
    if tamano and tamano[0] != tamano[1]:
        avisos.append(
            f"La fuente es {tamano[0]}x{tamano[1]}: se va a estirar a 320x320"
        )

    with tempfile.TemporaryDirectory() as tmp:
        frames = imaging.extract_gif_frames(path, Path(tmp), 0)
        if not frames:
            raise GifError("El GIF no contiene cuadros")

        delays = [delay for _, delay in frames]
        fuera = [d for d in delays
                 if d < imaging.MIN_FRAME_DELAY - 1e-6
                 or d > imaging.MAX_FRAME_DELAY + 1e-6]
        if fuera:
            raise GifError(
                f"Delays fuera de rango "
                f"[{imaging.MIN_FRAME_DELAY}, {imaging.MAX_FRAME_DELAY}]: "
                f"{min(fuera):.3f} - {max(fuera):.3f} s"
            )

        tamanos = []
        for indice, (cuadro, _) in enumerate(frames):
            entrada = cuadro
            if overlay:
                # Igual que el daemon: barra de temperaturas encima del cuadro.
                base = dashboard.load_base_image(cuadro, 0)
                compuesta = dashboard.overlay_temps(base, unit=unit)
                entrada = Path(tmp) / f"ov_{indice:04d}.png"
                compuesta.save(entrada)
            salida = Path(tmp) / f"check_{indice:04d}.jpg"
            try:
                imaging.convert_image(entrada, salida, rotate_degrees)
            except imaging.ImageError as exc:
                raise GifError(f"El cuadro {indice + 1} no cabe en el LCD: {exc}")
            tamanos.append(salida.stat().st_size)

        # El bucle con el ultimo cuadro repetido deja un salto visible.
        ultimo_repetido = (
            len(frames) > 1
            and frames[0][0].read_bytes() == frames[-1][0].read_bytes()
        )

    if max(tamanos) > MAX_BYTES:
        raise GifError(
            f"Hay cuadros que no caben en el LCD: {max(tamanos)} bytes > "
            f"{MAX_BYTES} ({MAX_CHUNKS} chunks)"
        )

    if ultimo_repetido:
        avisos.append("El primer y el ultimo cuadro son iguales: bucle con salto")

    return {
        "ruta": str(path),
        "cuadros": len(frames),
        "delay_min": min(delays),
        "delay_max": max(delays),
        "jpeg_min": min(tamanos),
        "jpeg_max": max(tamanos),
        "limite": MAX_BYTES,
        "margen": MAX_BYTES - max(tamanos),
        "tamano_fuente": tamano,
        "overlay": overlay,
        "avisos": avisos,
    }
