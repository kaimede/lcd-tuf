"""Conversion de imagenes a JPEG 320x320 compatible con el LCD.

El firmware es sensible al layout de marcadores JPEG, asi que el encoder de
referencia sigue siendo ffmpeg (ver docs/protocol.md). Pillow se usa solo como
respaldo cuando ffmpeg no esta disponible.
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .protocol import MAX_CHUNKS, PAYLOAD_LEN

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

MIN_FRAME_DELAY = 0.05
MAX_FRAME_DELAY = 2.0

# Tope de las llamadas a ffmpeg: un proceso colgado bloquearia el motor
# con el lock tomado y la pantalla se apagaria sin dejar rastro.
FFMPEG_TIMEOUT = 30
FFPROBE_TIMEOUT = 30
GIF_TIMEOUT = 120

# ffmpeg verificado en esta unidad (docs/protocol.md).
# Solo se vary -q:v: el resto (mjpeg, yuvj420p, huffman default) es lo que
# hace que el firmware acepte el JPEG.
JPEG_ARGS = [
    "-c:v", "mjpeg",
    "-pix_fmt", "yuvj420p",
    "-huffman", "default",
    "-q:v", "2",
]

# Escalera de calidad: se usa la primera que quepa en los 39 chunks.
QUALITY_LADDER = [2, 3, 4, 6, 8, 10, 12]


class ImageError(RuntimeError):
    pass


def ffmpeg_available() -> bool:
    return FFMPEG is not None


def _rotate_filter(rotate_degrees: int) -> str:
    vf = "scale=320:320"
    if rotate_degrees:
        vf += f",rotate={rotate_degrees}*PI/180"
    return vf


# Calidad que funciono por ultima vez para cada imagen, para no
# reintentar la escalera completa en cada ciclo.
_QUALITY_CACHE: dict[str, int] = {}

# Niveles de calidad ya anunciados, para no repetir el aviso por cada cuadro
# de un GIF.
_ANNOUNCED: set[int] = set()


def _quality_key(input_path: Path, rotate_degrees: int,
                 quality_key: str | None = None) -> str:
    """Clave del cache de calidad.

    La clave es el origen logico del contenido (por ejemplo, el GIF del
    que salen todos los cuadros), no el fichero de salida: en el modo
    GIF cada cuadro tiene el suyo, y con la salida como clave la
    escalera de calidad se recorreria entera para cada cuadro.
    """
    if quality_key:
        return f"{quality_key}|{rotate_degrees}"
    return f"{input_path}|{rotate_degrees}"


def convert_image(input_path: Path, output_path: Path, rotate_degrees: int = 0,
                  quality_key: str | None = None) -> Path:
    """Convierte cualquier imagen a JPEG 320x320 compatible.

    El LCD solo admite 39 chunks (~39 KB). Las imagenes con mucho detalle
    (fotos, wallpapers) se salen de ese limite con la calidad por defecto,
    asi que se va bajando la calidad hasta que el JPEG quepa.

    `quality_key` identifica el origen logico del contenido: todos los
    cuadros de un GIF comparten clave, asi que la escalera se recorre una
    sola vez.
    """
    output_path = Path(output_path)
    if FFMPEG:
        limite = MAX_CHUNKS * PAYLOAD_LEN
        clave = _quality_key(input_path, rotate_degrees, quality_key)
        cacheada = _QUALITY_CACHE.get(clave)
        escalera = list(QUALITY_LADDER)
        if cacheada and cacheada in escalera:
            # primero se prueba la calidad que ya funciono con esta imagen
            escalera.remove(cacheada)
            escalera.insert(0, cacheada)
        ultimo_error = ""
        for calidad in escalera:
            cmd = [
                FFMPEG, "-y", "-i", str(input_path),
                "-frames:v", "1",
                "-vf", _rotate_filter(rotate_degrees),
                "-c:v", "mjpeg",
                "-pix_fmt", "yuvj420p",
                "-huffman", "default",
                "-q:v", str(calidad),
                str(output_path),
            ]
            try:
                result = subprocess.run(cmd, capture_output=True,
                                        timeout=FFMPEG_TIMEOUT)
            except subprocess.TimeoutExpired as exc:
                raise ImageError(
                    f"ffmpeg no termino en {FFMPEG_TIMEOUT} s: "
                    f"{input_path.name}") from exc
            if result.returncode != 0:
                stderr = result.stderr.decode("utf-8", "replace").strip()
                raise ImageError(f"ffmpeg fallo ({result.returncode}): {stderr[-500:]}")
            tamano = output_path.stat().st_size
            if tamano <= limite:
                _QUALITY_CACHE[clave] = calidad
                if calidad != QUALITY_LADDER[0] and calidad not in _ANNOUNCED:
                    _ANNOUNCED.add(calidad)
                    print(f"Ajustada la calidad a q:v={calidad} "
                          f"({tamano} bytes) para que quepa en el LCD")
                return output_path
            ultimo_error = (f"La imagen ocupa {tamano} bytes y el LCD admite "
                            f"{limite} (39 chunks)")
        raise ImageError(ultimo_error or "La imagen no cabe en el LCD")
    return _convert_with_pillow(input_path, output_path, rotate_degrees)


def _convert_with_pillow(input_path: Path, output_path: Path,
                         rotate_degrees: int = 0) -> Path:
    """Respaldo cuando no hay ffmpeg."""
    from PIL import Image

    with Image.open(input_path) as im:
        im = im.convert("RGB")
        if rotate_degrees:
            im = im.rotate(-rotate_degrees, expand=True)
        im = im.resize((320, 320), Image.LANCZOS)
        limite = MAX_CHUNKS * PAYLOAD_LEN
        for calidad in (88, 80, 70, 60, 50):
            im.save(output_path, format="JPEG", quality=calidad, subsampling=2)
            if output_path.stat().st_size <= limite:
                return output_path
    raise ImageError("La imagen no cabe en el LCD")


def frame_timestamps(input_path: Path) -> list[float | None]:
    """Instante de cada cuadro; None si ffprobe no lo da.

    Los pts que no se pueden interpretar se conservan como None: si se
    saltan, los delays dejan de corresponder a los cuadros y el GIF se
    reproduce con duraciones equivocadas.
    """
    if not FFPROBE:
        return []
    result = subprocess.run(
        [
            FFPROBE, "-v", "error", "-select_streams", "v:0",
            "-show_entries", "frame=pts_time", "-of", "csv=p=0",
            str(input_path),
        ],
        capture_output=True,
        text=True,
        timeout=FFPROBE_TIMEOUT,
    )
    times: list[float | None] = []
    for line in result.stdout.strip().splitlines():
        if not line:
            continue
        try:
            times.append(float(line))
        except ValueError:
            times.append(None)
    return times


def frame_delays(input_path: Path) -> list[float]:
    """Duracion de cada cuadro en segundos, limitada a [0.05, 2.0]."""
    pts = frame_timestamps(input_path)
    if len(pts) <= 1:
        return []
    delays: list[float | None] = []
    for i in range(len(pts) - 1):
        if pts[i] is None or pts[i + 1] is None:
            delays.append(None)
            continue
        delay = pts[i + 1] - pts[i]
        if delay <= 0:
            delay = MIN_FRAME_DELAY
        delays.append(max(MIN_FRAME_DELAY, min(delay, MAX_FRAME_DELAY)))
    conocidos = [d for d in delays if d is not None]
    media = (sum(conocidos) / len(conocidos) if conocidos else MIN_FRAME_DELAY)
    rellenados = [d if d is not None else media for d in delays]
    rellenados.append(max(MIN_FRAME_DELAY, min(media, MAX_FRAME_DELAY)))
    return rellenados


def extract_gif_frames(input_path: Path, tmp_dir: Path,
                       rotate_degrees: int = 0) -> list[tuple[Path, float]]:
    """Extrae los cuadros del GIF con su duracion."""
    tmp_dir = Path(tmp_dir)
    # Los cuadros de un GIF anterior pueden seguir en el directorio: si el
    # nuevo tiene menos cuadros, los sobrantes se cuelan en la lista y los
    # delays dejan de cuadrar (el GIF se reproduce a 2 s por cuadro). Se
    # borra lo que haya antes de extraer.
    for viejo in tmp_dir.glob("frame_*.jpg"):
        try:
            viejo.unlink()
        except OSError:
            pass
    if FFMPEG:
        # El directorio de salida puede no existir: ffmpeg falla entonces
        # con un error que no explica nada.
        tmp_dir.mkdir(parents=True, exist_ok=True)
        try:
            subprocess.run(
                [
                    FFMPEG, "-y", "-i", str(input_path),
                    "-vf", _rotate_filter(rotate_degrees),
                    *JPEG_ARGS,
                    str(tmp_dir / "frame_%04d.jpg"),
                ],
                check=True,
                capture_output=True,
                timeout=GIF_TIMEOUT,
            )
        except subprocess.TimeoutExpired as exc:
            raise ImageError(
                f"ffmpeg no termino de extraer el GIF en {GIF_TIMEOUT} s"
            ) from exc
        except subprocess.CalledProcessError as exc:
            cola = (exc.stderr or b"").decode("utf-8", "replace").strip()
            raise ImageError(
                f"ffmpeg fallo al extraer el GIF: {cola[-500:]}"
            ) from exc
        frames = sorted(tmp_dir.glob("frame_*.jpg"))
        delays = frame_delays(input_path)
        if len(delays) != len(frames):
            # Los delays no cuadran con los cuadros: se avisa en vez de
            # dejar el GIF entero a 2 s por cuadro sin decir nada.
            print(f"El GIF tiene {len(frames)} cuadros y {len(delays)} "
                  "duraciones: se usan duraciones por defecto")
            delays = (list(delays) + [MAX_FRAME_DELAY] * len(frames))
            delays = delays[:len(frames)]
        return list(zip(frames, delays))

    from PIL import Image

    frames: list[tuple[Path, float]] = []
    with Image.open(input_path) as im:
        index = 0
        while True:
            frame = im.convert("RGB")
            if rotate_degrees:
                frame = frame.rotate(-rotate_degrees, expand=True)
            frame = frame.resize((320, 320), Image.LANCZOS)
            path = tmp_dir / f"frame_{index:04d}.jpg"
            frame.save(path, format="JPEG", quality=88, subsampling=2)
            duration = im.info.get("duration", 100) or 100
            delay = max(MIN_FRAME_DELAY, min(duration / 1000.0, MAX_FRAME_DELAY))
            frames.append((path, delay))
            index += 1
            try:
                im.seek(im.tell() + 1)
            except EOFError:
                break
    return frames


def check_jpeg_size(jpeg_data: bytes) -> None:
    if len(jpeg_data) > MAX_CHUNKS * (1024 - 4):
        raise ImageError(
            f"Imagen demasiado grande: {len(jpeg_data)} bytes supera "
            f"{MAX_CHUNKS} chunks"
        )
