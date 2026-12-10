# Plan: GIF "gamer" para el LCD del TUF

Plan de trabajo, todavia no ejecutado. Datos de contexto medidos en esta
maquina (no copiados de la documentacion del fabricante).

## 0. Resultado (plan ejecutado)

- Estilo elegido: pixel art 8-bit con neon (seccion 4, opcion 2 con base
  pixel art).
- Arte base: `assets/gamer-base.jpg` (4096x4096). GIF final: `gamer.gif`
  (320x320, 29 cuadros, 12 fps, 645 KB).
- Pipeline reproducible: `scripts/build-gamer-gif.sh`.
- Comprobacion antes de tocar el hardware: `scripts/check-gif.py` (modulo
  `lcdtuf/gifcheck.py`), con test en `tests/test_lcdtuf.py`.
- Bug encontrado de paso: al cambiar de un GIF con 36 cuadros a otro con 29,
  los cuadros del anterior se quedaban en el directorio de trabajo, los delays
  dejaban de cuadrar y **el GIF entero se reproducia a 2 s por cuadro**
  (0,5 fps). Se corrige en `lcdtuf/imaging.py::extract_gif_frames` borrando
  los cuadros viejos antes de extraer.
- Documentacion del resultado: [docs/gif-gamer.md](gif-gamer.md).

## 1. Objetivo

Un GIF animado con estetica gamer que el panel pueda reproducir sin parpadeos:
ciclo continuo, sin roturas de bucle, cada cuadro dentro del limite de
chunks del LCD y con la barra de temperaturas siempre legible.

## 2. Como funciona hoy el modo GIF

Medido sobre `cyber-punk.gif` con el codigo del repo:

| Dato | Valor |
|---|---|
| Fuente | 498x390 (se estira a 320x320 con `scale=320:320`) |
| Cuadros | 36 |
| Duracion por cuadro | 0,05 s (20 fps) |
| Peso del GIF | 2,2 MB |
| JPEG de cada cuadro tras `imaging.convert_image` | 14,5 KB - 24,7 KB |
| Limite del panel | 39 chunks x 1020 B = 39.780 B |

Cadena real (ver `lcdtuf/engine.py::_prepare_gif`):

```text
GIF fuente
  -> ffmpeg extrae cuadros (mjpeg, yuvj420p, huffman default, q:v 2)
  -> Pillow superpone la barra de temperaturas (si overlay_temps = true)
  -> imaging.convert_image(...) reencoda con la escalera de calidad
  -> prepare_packets() -> chunks HID de 1024 B
  -> envio HID, un cuadro cada vez, con su delay
```

El daemon (modo `gif`) repite el ciclo de forma continua: no usa
`interval_ms`, solo el delay de cada cuadro.

## 3. Restricciones que manda el panel

| Restriccion | Valor | Consecuencia practica |
|---|---|---|
| Tamano maximo del JPEG | 39.780 B | Nada de ruido/grano: pixel art o formas planas |
| JPEG baseline 320x320 | obligatorio | La fuente debe entregarse **cuadrada** (si no, `scale=320:320` la deforma) |
| Delay minimo | 0,05 s | 20 fps es el techo; ahi el panel no devuelve ack (documentado) |
| Delay maximo | 2,0 s | Sin limite practico para nosotros |
| Sin persistencia | - | Hay que reenviar el ciclo entero, sin cortes |

Restricciones propias de este repo (no del panel):

- El artwork se envia **rotado 180 grados** (`display.rotate_degrees = 180`).
  El `cyber-punk.gif` esta authored derecho y se ve derecho en el panel, asi que
  el GIF nuevo se authored igual: **derecho en la fuente**.
- Con `overlay_temps = true`, la barra de temperaturas se dibuja en la parte
  **inferior de la fuente** y al rotar sale arriba en el buffer, que en el
  panel queda abajo y legible. Es decir: **la franja inferior de la fuente
  queda tapada**; lo importante va en los 270 px de arriba.
- El GIF se relee del disco en cada `prepare()`, asi que conviene que pese poco
  (el actual, 2,2 MB, va bien).

## 4. Estilos propuestos

| # | Estilo | Como se hace | Ventajas | Inconvenientes |
|---|---|---|---|---|
| 1 | **Pixel art arcade 8-bit** (recomendado) | Se dibuja con Pillow: spaceship, corazon, monedas, tipografia tipo PRESS START | Comprime a un suspiro (< 12 KB/cuadro), se lee a 320 px, el bucle encaja perfecto | Estetica "clasicita", poco_original si no se cuida |
| 2 | **Neon/glitch RGB-split** | Una imagen base (generate_image) + filtros ffmpeg (zoom, split RGB, eq) | Aspecto moderno, "gamer" de verdad | Riesgo de pasar de 39 KB por cuadro; hay que controlar la calidad |
| 3 | **Mojibake retro** (consola/CRT) | Base + scanlines + curvas + texto pixelado | Muy identificable, comprime bien | El texto puede quedar ilegible a 320 px con rotacion |

Recomendacion: **2 con base pixel-art** (base 8-bit generada + animacion por
ffmpeg). Se hereda la compresion del pixel art y se consigue el aspecto neon.
Si sale demasiado pesada, se degrada a la 1 sin tocar el resto del pipeline.

## 5. Pipeline de generacion

### 5.1 Arte base

Una sola imagen (no una por cuadro): eso garantiza que los cuadros sean
coherentes entre si.

- Ubicacion: `assets/gamer-base.png`, 1024x1024 (se reduce a 320).
- Estilo: pixel art de 8/16 bits, fondo oscuro, paleta limitada, motivo
  centrado en los 270 px superiores.
- Origen: `generate_image` (IA) o Pillow si se prefiere 100 % procedural.

### 5.2 Animacion (ffmpeg)

```bash
ffmpeg -y -stream_loop -1 -i assets/gamer-base.png -t 2.4 \
  -vf "scale=1024:1024:flags=lanczos,\
crop=880:880:iw/2-440+sin(t*2)*10:ih/2-440+cos(t*3)*10,\
scale=320:320:flags=lanczos,\
eq=brightness=0.05*sin(t*4):saturation=1.15,\
fps=12" \
  -c:v gif ...
```

- 12 fps (0,083 s por cuadro): por debajo del limite de ack, con margen.
- El movimiento (zoom + desplazamiento) se genera con expresiones de ffmpeg,
  de modo que el bucle vuelve al punto de partida (mismo periodo que la
  duracion).
- Alternativa de glitch RGB: `split[a][b];[a]crop=...,...[c];[c][b]blend=all_mode=screen`
  aplicada solo a 2-3 cuadros del bucle (un "glitch" puntual).

### 5.3 Codificacion del GIF

```bash
ffmpeg -y -i frames/%04d.png \
  -vf "fps=12,scale=320:320:flags=lanczos,split[s0][s1];\
[s0]palettegen=stats_mode=diff:max_colors=64[p];\
[s1][p]paletteuse=dither=bayer:bayer_scale=4" \
  -loop 0 gamer.gif
```

- `max_colors=64` + dithering bayer: en un LCD de 320 px con paleta propia
  queda mas limpio que 256 colores con ruido.
- Salida esperada: 0,3 - 1,5 MB (el limite real es el JPEG por cuadro, no el
  GIF).

## 6. Verificacion (obligatoria antes de tocar el hardware)

Nuevo script `scripts/check-gif.py`, que usa el codigo del repo:

1. `imaging.extract_gif_frames()` -> nº de cuadros y delays.
2. Por cada cuadro: `imaging.convert_image(cuadro, jpeg, rotate=180)` y
   comprobar `len(jpeg) <= 39780`.
3. Comprobar que los delays estan en `[0,05, 2,0]`.
4. Comprobar que la fuente es cuadrada (o avisar de que se deformara).
5. Avisar si el primer y el ultimo cuadro son identicos (bucle con cuadro
   duplicado).

Ademas, un test en `tests/test_lcdtuf.py` con un GIF de 2 cuadros sinteticos
(generado en `tempfile`), siguiendo el estilo del test existente
`test_gif_frames`.

## 7. Prueba en hardware

1. `./lcd-tuf show gamer.gif --gif` (prueba puntual, sin tocar el servicio).
2. Mirar el panel: orientacion, bucle sin cortes, barra de temps legible.
3. Si vale: `config.toml` -> `source.path = ".../gamer.gif"`, `mode = "gif"`,
   `sudo systemctl restart lcd-tuf` (el daemon recarga solo si cambia el TOML).
4. `git checkout -b feat/gif-gamer` desde `main`, un commit por cambio logico:
   `Add gamer GIF for the panel`, `Add GIF size and timing checker`.

## 8. Entregables

| Fichero | Que es |
|---|---|
| `assets/gamer-base.png` | Arte base (versionado o ignorado, segun tamaño) |
| `gamer.gif` | El GIF final, junto a `cyber-punk.gif` |
| `scripts/build-gamer-gif.sh` | Pipeline reproducible (base -> animacion -> GIF) |
| `scripts/check-gif.py` | Verificacion de tamaño, delays y formato |
| `docs/gif-gamer.md` | Como se regenera y que limites tiene |
| `tests/test_lcdtuf.py` | Test del checker con GIF sintetico |

## 9. Riesgos

| Riesgo | Mitigacion |
|---|---|
| Cuadros > 39.780 B | La escalera de calidad ya lo resuelve (`q:v` 2->12), pero se avisa antes de tocar el hardware |
| Glitch/zoom genera ruido que no comprime | Base pixel art + `max_colors=64`; el checker lo detecta antes |
| 20 fps = sin ack y saltos | 12 fps con margen |
| La barra de temps tapa la franja inferior de la fuente | El arte se compone con el 85 % util arriba |
| El GIF fuente se deforma si no es cuadrado | Se entrega cuadrado y el checker lo avisa |
| Bucle con salto al volver al primer cuadro | Mismo periodo en la animacion y ultimo cuadro distinto del primero |

## 10. Decision pendiente

Elegir estilo (1, 2 o 3 de la seccion 4). Con eso se ejecuta el pipeline de
la seccion 5 y se pasa a la verificacion de la seccion 6.
