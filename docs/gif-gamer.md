# GIF "gamer" del panel

El GIF del LCD (320x320, 29 cuadros, 12 fps) y como regenerarlo.

## Ficheros

| Fichero | Que es |
|---|---|
| `assets/gamer-base.jpg` | Arte base (pixel art 8-bit, 4096x4096) |
| `gamer.gif` | El GIF final que reproduce el panel |
| `scripts/build-gamer-gif.sh` | Pipeline reproducible: base -> cuadros -> GIF |
| `scripts/check-gif.py` | Comprueba que el GIF cabe en el panel |
| `lcdtuf/gifcheck.py` | La misma comprobacion, como modulo del paquete |

## Regenerar el GIF

```bash
./scripts/build-gamer-gif.sh            # assets/gamer-base.jpg -> gamer.gif
python3 scripts/check-gif.py gamer.gif --overlay
```

El pipeline es:

1. `scale=1024:1024:flags=neighbor` -> el arte se reduce con vecino mas
   cercano y mantiene el aire a pixel.
2. `scale` con `eval=frame` -> un zoom lento; la expresion usa un seno cuyo
   periodo es la duracion del bucle, asi que el ultimo cuadro enlaza con el
   primero.
3. `crop` centrado de 920x920 y `scale=320:320`.
4. `eq` -> pulso de brillo y saturacion al ritmo del bucle.
5. `fps=12` y codificacion con paleta global de 64 colores y dithering bayer.

Parametros: `scripts/build-gamer-gif.sh` usa `FPS=12`, `DUR=2.4`,
`MAX_COLORS=64`.

## Como se reproduce

El daemon extrae los cuadros del GIF, superpone la barra de temperaturas (si
`display.overlay_temps` esta activo), los convierte a JPEG con el encoder
compatible y los envia uno a uno con el delay de cada cuadro.

## Limites que hay que respetar

| Limite | Valor |
|---|---|
| JPEG por cuadro | 39.780 bytes (39 chunks x 1020) |
| Delay por cuadro | entre 0,05 s y 2,0 s |
| Fuente | cuadrada: si no, `scale=320:320` la deforma |
| Peso del GIF | conviene que no pase de unos pocos MB (se relee al preparar) |

Medido para `gamer.gif`:

| Dato | Valor |
|---|---|
| Cuadros | 29 |
| Delay | 0,080 - 0,090 s (12 fps) |
| JPEG por cuadro | 30.565 - 32.324 B con la barra de temperaturas |
| Margen hasta el limite | 7.456 B |

## La orientacion del arte

El daemon manda los cuadros rotados 180 grados (`source.rotate_degrees`), de
modo que el arte se authored **derecho** en el GIF: es lo que se ve derecho en
el panel. La barra de temperatures se dibuja en la parte inferior de la fuente
y, al rotar, queda arriba en el buffer y abajo en el panel.

## Aviso: cuadros de un GIF anterior

`lcdtuf/imaging.py::extract_gif_frames` borra los cuadros que quedaran de una
extraccion anterior. Sin esa limpieza, al cambiar de un GIF con 36 cuadros a
otro con 29, los 7 sobrantes se colaban en la lista, los delays no cuadraban
con el numero de cuadros y **todo** el GIF se reproducia a 2 s por cuadro
(0,5 fps en vez de 12). Hay un test que lo cubre:
`tests/test_lcdtuf.py::test_gif_frames_drops_stale_frames`.
