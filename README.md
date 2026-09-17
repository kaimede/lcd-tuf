# LCD TUF Gaming LC III 360 ARGB LCD - Control en CachyOS

Script para mostrar imágenes en la pantalla LCD del refrigerador
ASUS TUF Gaming LC III 360 ARGB LCD (USB `0b05:1c7b`) desde Linux.

## Archivos

| Archivo | Descripcion |
|---|---|
| `lcd-show.py` | Script principal. Python puro, sin dependencias de terceros. Usa `ffmpeg` (ya instalado) para convertir la imagen a un JPEG 320x320 compatible con la pantalla. |
| `screen.jpg` | Imagen de prueba (320x320). |
| `cyber-punk.gif` | GIF animado de ejemplo para el modo `--gif` (320x320). |
| `config.toml` | Configuracion de referencia (formato del repo `lcdd`). |
| `docs/protocol.md` | Protocolo USB invertido (formato de paquetes HID) + verificaciones en este equipo. |
| `docs/rust-service.md` | Diseno del servicio (referencia). |
| `docs/README-lcdd.md` | README del proyecto `lcdd` que sirvio de base. |
| `docs/TROUBLESHOOTING.md` | Guia de problemas conocidos y soluciones. |

## Requisitos previos

El kernel debe tener las interfaces del refrigerador atadas al driver `usbhid`.
Si `lsusb -t` muestra `Driver=[none]` (ocurre tras errores de suspend/resume),
re-ata el driver:

```bash
echo -n "8-10:1.0" | sudo tee /sys/bus/usb/drivers/usbhid/bind
echo -n "8-10:1.1" | sudo tee /sys/bus/usb/drivers/usbhid/bind
```

Verifica que existen los nodos:

```bash
ls /dev/hidraw8 /dev/hidraw9
```

## Uso

Mostrar la imagen de prueba de forma continua (déjalo corriendo):

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py ~/Documentos/lcd-tuf/screen.jpg
```

Mostrar tu propia imagen o foto:

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py /ruta/a/tu/foto.png
```

Subir una sola vez (la pantalla se borra a los pocos segundos):

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py ~/Documentos/lcd-tuf/screen.jpg --once
```

Opciones utiles: `--interval <segundos>` (intervalo de re-envio, por defecto 2),
`--raw` (enviar el JPEG tal cual, sin convertir en ffmpeg),
`--rotate <grados>` (rotar 0/90/180/270, util para fotos al reves).

### Animaciones (GIF)

Mostrar un GIF animado de forma continua:

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py animacion.gif --gif
```

Una sola vuelta de la animacion:

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py animacion.gif --gif --once
```

Notas del modo `--gif`:

- La duracion de cada cuadro se toma del propio GIF (rango `0.05`-`2.0` s).
- El ultimo cuadro usa el intervalo medio entre cuadros en lugar de la duracion
  total del GIF, para que la animacion no se detenga 1-2 s al cerrar cada vuelta.
- El script reenvia el paquete de sesion al inicio de cada vuelta para que el
  replay no se detenga.
- El dispositivo no confirma todos los cuadros rapidos; el aviso
  `No ack from device (non-fatal, continuing...)` es informativo, no un fallo.
- `--rotate` tambien se aplica a los cuadros del GIF.
- No se puede combinar con `--raw`.

### Temperatura del equipo (modo `--temps`)

Mostrar en vivo las temperaturas de CPU, GPU y NVMe (sin archivo de imagen):

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py --temps --interval 1
```

- `--interval 1` actualiza el dato cada segundo (por defecto son 2 s).
- Las temperaturas se leen de `/sys/class/hwmon` (k10temp para CPU AMD,
  amdgpu para GPU, nvme para el disco) y no requieren `lm_sensors`.
- Requiere Pillow (`python3 -m pip install pillow` en caso de faltar) para
  dibujar la tarjeta; ffmpeg sigue haciendo la conversion a JPEG.
- Sensor ausente se muestra como `--`.
- No se puede combinar con `--gif` ni `--raw`.

### Temperatura superpuesta sobre una imagen (`--overlay`)

Mostrar tu imagen o foto con las temperaturas CPU/GPU/NVMe en vivo en la
esquina inferior:

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py 1273320.jpg --overlay --interval 1
```

- `--rotate` tambien se aplica a la imagen de fondo.
- Requiere Pillow igual que `--temps`. No combina con `--temps`, `--gif` ni
  `--raw`.
- La barra de texto se ajusta al alto de la linea (mas compacta), con el texto
  centrado verticalmente y un margen de 8 px al borde inferior de la pantalla.

## Como funciona

- Se envia un paquete de "sesion" de 440 bytes (interfaz 0). Hay que
  reenviarlo periodicamente para que la pantalla no "se duerma".
- La imagen se convierte a JPEG 320x320 (marca conocida como compatible) y se
  parte en paquetes HID de 1024 bytes (cabecera de 4 bytes + datos, interfaz 1).
- La pantalla se borra si no recibe datos: hay que re-enviar la imagen de forma
  continua (por eso el bucle).

## Reconocimiento

Este proyecto no seria posible sin el trabajo de **BeiyanYunyi** y su
repositorio [`lcdd`](https://github.com/BeiyanYunyi/lcdd), que invertio el
protocolo USB de la pantalla (paquetes HID, init de 440 bytes, ack de 16
bytes, JPEG 320x320) mediante capturas del software de ASUS.

- El `script lcd-show.py` es una reimplementacion propia en Python puro, no
  un fork ni binario compilado de `lcdd`.
- `docs/protocol.md` y `docs/rust-service.md` contienen documentacion original
  de `lcdd` (el protocolo en `protocol.md` y el diseno del servicio en
  `rust-service.md`), conservada con su reconocimiento.
- El repositorio `lcdd` fue eliminado tras documentar el protocolo; no se
  ejecuto codigo de terceros en ningun momento.
- ASUS y toda la parte del protocolo son de sus respectivos autores.

## Detalles verificados en este equipo

- VID/PID propio de esta unidad: `0b05:1c7b` (el repo `lcdd` usa `1ca9`).
- Interfaz 0: paquete init de 440 bytes -> `/dev/hidraw8`.
- Interfaz 1: imagen 1024 bytes + ack de 16 bytes -> `/dev/hidraw9`.
- Confirmado: la pantalla NO guarda la ultima imagen (se borra sin software).