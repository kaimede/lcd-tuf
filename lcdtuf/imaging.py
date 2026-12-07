"""Conversion de imagenes a JPEG 320x320 compatible con el LCD.

El firmware es sensible al layout de marcadores JPEG, asi que el encoder de
referencia sigue siendo ffmpeg (ver docs/protocol.md). Pillow se usa solo como
respaldo cuando ffmpeg no esta disponible.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .protocol import MAX_CHUNKS

FFMPEG = shutil.which("ffmpeg")
FFPROBE = shutil.which("ffprobe")

MIN_FRAME_DELAY = 0.05
MAX_FRAME_DELAY = 2.0

# ffmpeg verificado en esta unidad (docs/protocol.md).
JPEG_ARGS = [
    "-c:v", "mjpeg",
    "-pix_fmt", "yuvj420p",
    "-huffman", "default",
    "-q:v", "2",
]


class ImageError(RuntimeError):
    pass


def ffmpeg_available() -> bool:
    return FFMPEG is not None


def _rotate_filter(rotate_degrees: int) -> str:
    vf = "scale=320:320"
    if rotate_degrees:
        vf += f",rotate={rotate_degrees}*PI/180"
    return vf


def convert_image(input_path: Path, output_path: Path, rotate_degrees: int = 0) -> Path:
    """Convierte cualquier imagen a JPEG 320x320 compatible."""
    output_path = Path(output_path)
    if FFMPEG:
        cmd = [
            FFMPEG, "-y", "-i", str(input_path),
            "-frames:v", "1",
            "-vf", _rotate_filter(rotate_degrees),
            *JPEG_ARGS,
            str(output_path),
        ]
        result = subprocess.run(cmd, capture_output=True)
        if result.returncode != 0:
            stderr = result.stderr.decode("utf-8", "replace").strip()
            raise ImageError(f"ffmpeg fallo ({result.returncode}): {stderr[-500:]}")
        return output_path

    from PIL import Image

    with Image.open(input_path) as im:
        im = im.convert("RGB")
        if rotate_degrees:
            im = im.rotate(-rotate_degrees, expand=True)
        im = im.resize((320, 320), Image.LANCZOS)
        im.save(output_path, format="JPEG", quality=88, subsampling=2)
    return output_path


def frame_timestamps(input_path: Path) -> list[float]:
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
    )
    times = []
    for line in result.stdout.strip().splitlines():
        if not line:
            continue
        try:
            times.append(float(line))
        except ValueError:
            pass
    return times


def frame_delays(input_path: Path) -> list[float]:
    """Duracion de cada cuadro en segundos, limitada a [0.05, 2.0]."""
    pts = frame_timestamps(input_path)
    if len(pts) <= 1:
        return []
    delays = []
    for i in range(len(pts) - 1):
        delay = pts[i + 1] - pts[i]
        if delay <= 0:
            delay = MIN_FRAME_DELAY
        delays.append(max(MIN_FRAME_DELAY, min(delay, MAX_FRAME_DELAY)))
    avg = sum(delays) / len(delays) if len(delays) > 1 else MIN_FRAME_DELAY
    delays.append(max(MIN_FRAME_DELAY, min(avg, MAX_FRAME_DELAY)))
    return delays


def extract_gif_frames(input_path: Path, tmp_dir: Path,
                       rotate_degrees: int = 0) -> list[tuple[Path, float]]:
    """Extrae los cuadros del GIF con su duracion."""
    tmp_dir = Path(tmp_dir)
    if FFMPEG:
        subprocess.run(
            [
                FFMPEG, "-y", "-i", str(input_path),
                "-vf", _rotate_filter(rotate_degrees),
                *JPEG_ARGS,
                str(tmp_dir / "frame_%04d.jpg"),
            ],
            check=True,
            capture_output=True,
        )
        frames = sorted(tmp_dir.glob("frame_*.jpg"))
        delays = frame_delays(input_path)
        if len(frames) != len(delays):
            delays = [MAX_FRAME_DELAY] * len(frames)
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
