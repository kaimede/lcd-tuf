#!/usr/bin/env python3
"""Verifica que un GIF se puede reproducir en el LCD del TUF.

Uso: python3 scripts/check-gif.py [ruta.gif] [--rotate 180]
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lcdtuf.gifcheck import GifError, check_gif  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("gif", nargs="?", default="gamer.gif",
                        help="Ruta del GIF (por defecto gamer.gif)")
    parser.add_argument("--rotate", type=int, default=180,
                        help="Rotacion aplicada al enviar (por defecto 180)")
    parser.add_argument("--overlay", action="store_true",
                        help="Componer la barra de temperaturas, como el daemon")
    args = parser.parse_args()

    try:
        info = check_gif(Path(args.gif), args.rotate, overlay=args.overlay)
    except GifError as exc:
        print(f"FALLO: {exc}")
        return 1
    except Exception as exc:  # pragma: no cover - errores inesperados
        print(f"ERROR: {exc}")
        return 2

    print(f"OK  {info['ruta']}")
    print(f"    fuente          : {info['tamano_fuente']}")
    print(f"    cuadros         : {info['cuadros']}")
    print(f"    delay           : {info['delay_min']:.3f} - {info['delay_max']:.3f} s")
    print(f"    JPEG por cuadro : {info['jpeg_min']} - {info['jpeg_max']} bytes "
          f"(limite {info['limite']}, margen {info['margen']})")
    for aviso in info["avisos"]:
        print(f"    aviso: {aviso}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
