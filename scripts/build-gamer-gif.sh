#!/usr/bin/env bash
# Construye el GIF "gamer" del panel a partir del arte base.
#
# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later
#
# El bucle es continuo: la duracion coincide con el periodo de las
# sinusoides del filtro, asi que el ultimo cuadro enlaza con el primero.
#
# Uso: scripts/build-gamer-gif.sh [arte_base] [salida.gif]

set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="${1:-$REPO/assets/gamer-base.jpg}"
OUT="${2:-$REPO/gamer.gif}"

FPS=12
DUR=2.4
MAX_COLORS=64

command -v ffmpeg >/dev/null 2>&1 || {
    echo "Falta ffmpeg (necesario para construir el GIF)" >&2
    exit 1
}

if [ ! -f "$BASE" ]; then
    echo "No existe el arte base: $BASE" >&2
    exit 1
fi

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/frames"

# 1. Arte base -> secuencia de cuadros.
#    - scale neighbor: mantiene el aire a pixel.
#    - scale con eval=frame: zoom lento, la expresion vuelve al punto de
#      partida porque el seno tiene el periodo de la duracion del bucle.
#    - crop centrado: recorta la zona estable del arte.
#    - eq: pulso de brillo y saturacion al ritmo del bucle.
echo "Generando cuadros..."
ffmpeg -y -v error -loop 1 -i "$BASE" -t "$DUR" \
    -vf "scale=1024:1024:flags=neighbor,\
scale=w='1024*(1+0.05*sin(2*PI*t/$DUR))':h='1024*(1+0.05*sin(2*PI*t/$DUR))':eval=frame,\
crop=w=920:h=920:x='(iw-ow)/2':y='(ih-oh)/2',\
scale=320:320:flags=lanczos,\
eq=brightness='0.05*sin(2*PI*t/$DUR)':saturation=1.2,\
fps=$FPS,format=rgb24" \
    "$TMP/frames/%04d.png"

# 2. Cuadros -> GIF con paleta propia.
#    64 colores y dithering bayer: en 320 px queda mas limpio que 256.
echo "Codificando GIF..."
ffmpeg -y -v error -framerate "$FPS" -i "$TMP/frames/%04d.png" \
    -vf "split[s0][s1];[s0]palettegen=stats_mode=diff:max_colors=$MAX_COLORS[p];\
[s1][p]paletteuse=dither=bayer:bayer_scale=4" \
    -loop 0 "$OUT"

echo "GIF generado: $OUT ($(du -h "$OUT" | cut -f1))"
echo "Comprueba con: python3 scripts/check-gif.py $OUT"
