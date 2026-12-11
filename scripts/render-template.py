#!/usr/bin/env python3
"""Sustituye los marcadores de una plantilla.

    render-template.py PLANTILLA DESTINO CLAVE=VALOR [CLAVE=VALOR ...]

Escribe el resultado en DESTINO. Se usa en vez de sed porque en el lado de
la sustitucion de sed, & significa "el texto que acaba de coincidir": una
ruta con & (o con |) rompia la unidad generada.

Copyright (C) 2026 Luis
SPDX-License-Identifier: AGPL-3.0-or-later
"""

from __future__ import annotations

import sys


def render(text: str, values: dict[str, str]) -> str:
    """Sustituye los marcadores __CLAVE__ por su valor."""
    for key, value in values.items():
        text = text.replace(f"__{key}__", value)
    return text


def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print("uso: render-template.py PLANTILLA DESTINO CLAVE=VALOR ...",
              file=sys.stderr)
        return 2
    plantilla, destino = argv[1], argv[2]
    values: dict[str, str] = {}
    for par in argv[3:]:
        key, _, value = par.partition("=")
        values[key] = value
    try:
        if plantilla == "-":
            text = sys.stdin.read()
        else:
            with open(plantilla, encoding="utf-8") as fh:
                text = fh.read()
    except OSError as exc:
        print(f"No se pudo leer {plantilla}: {exc}", file=sys.stderr)
        return 1
    contenido = render(text, values)
    if destino == "-":
        sys.stdout.write(contenido)
        return 0
    try:
        with open(destino, "w", encoding="utf-8") as fh:
            fh.write(contenido)
    except OSError as exc:
        print(f"No se pudo escribir {destino}: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
