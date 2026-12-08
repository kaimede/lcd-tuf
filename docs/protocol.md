# Protocolo USB del LCD del ASUS TUF Gaming LC III 360 ARGB

Estas notas describen como se le habla al panel LCD por USB. Todo lo que
aparece aqui se verifico en hardware real o se dedujo de capturas de trafico
publicadas por la comunidad:

- [`lcdd`](https://github.com/BeiyanYunyi/lcdd) de **BeiyanYunyi**: el
  paquete de sesion, el formato de las cabeceras de los chunks y el comando
  de ffmpeg que produce un JPEG compatible.
- [`usb-rea`](https://github.com/emirmrkaljevic/usb-rea) de **emirmrkaljevic**:
  un caso de estudio con una captura USBPcap real de este mismo modelo, del
  que sale el detalle del byte de brillo.

La implementacion de este proyecto es propia y esta escrita desde cero.

Cuando un dato no esta totalmente aclarado se deja como observacion cruda en
lugar de inventar una explicacion.

## Identidad del dispositivo

- Panel de este equipo: `VID:PID = 0b05:1c7b` (TUF Gaming LC III 360 ARGB).
- La captura original de `lcdd` se hizo sobre un panel `0b05:1ca9`.
- El protocolo es el mismo en ambos; solo cambia el identificador USB y la
  temperatura del panel.

## Configuracion USB

El panel expone dos interfaces HID.

### Interfaz 0 (canal de sesion)

- Clase HID
- Endpoint OUT `0x01`, interrump, `wMaxPacketSize = 440`
- Endpoint IN `0x82`, interrupt, `wMaxPacketSize = 440`

### Interfaz 1 (canal de imagen)

- Clase HID
- Endpoint OUT `0x03`, interrupt, `wMaxPacketSize = 1024`
- Endpoint IN `0x84`, interrupt, `wMaxPacketSize = 16`

No se observaron peticiones de control HID propias del panel: el trafico de
control de la captura es solo lectura de descriptores estandar.

## Los tres canales de trafico

### Paquete de sesion (init) por `0x01`

- Longitud: `440` bytes
- Prefijo:

```text
12 01 00 80 64 00 00 00
```

- El resto del paquete es relleno a cero.

Sirve para abrir una sesion antes de mandar imagen. Un unico paquete de este
tipo es suficiente para arrancar.

### El byte 4 es el brillo

El quinto byte del paquete de sesion es el **brillo del panel en
porcentaje**:

| Valor | Brillo |
|---|---|
| `0x00` | 0 % (apagado) |
| `0x32` | 50 % |
| `0x64` | 100 % |

Esto se deduce de las capturas USB del software de ASUS: los cuatro
escrituras de 440 bytes que aparecen en la captura cambian solo ese byte
(`00`, `32`, `64`, `64`) y coinciden con el brillo que se estaba
eligiendo en ese momento en la interfaz del programa.

Verificado tambien en este equipo: el panel acepta el byte con cualquier
valor entre 0 y 100 sin dar error, y el cambio se aplica al instante.

La consecuencia practica es que **el brillo se cambia reenviando el paquete
de sesion**, sin necesidad de reiniciar nada ni de tocar el contenido que se
esta mostrando. En este proyecto es la clave `display.brightness` y el
slider "Brillo del panel" de la GUI.

Detalle importante discovered probando: **hay que reenviarlo cada cierto
tiempo**. Si se manda una sola vez, el panel se "duerme": la animacion se
detiene y solo vuelve a arrancar cuando llega un init nuevo. Por eso el
daemon reenvia el init al inicio de cada ciclo de imagen, con lo que la
animacion queda continua y sin parpadeos.

### Canal de imagen por `0x03`

- Cada escritura HID mide `1024` bytes.
- Los primeros 4 bytes son cabecera de transporte.
- Los `1020` bytes restantes llevan el JPEG (o relleno a cero en el ultimo).

La cabecera del primer paquete de una rafaga anuncia cuantos paquetes lleva la
imagen:

```text
08 <n> 00 80
```

Ejemplos: 20 chunks -> `08 14 00 80`, 21 -> `08 15 00 80`, 22 ->
`08 16 00 80`.

Los paquetes siguientes numeran su posicion dentro de la rafaga:

```text
08 01 00 00
08 02 00 00
...
08 <n - 1> 00 00
```

Detras de la cabecera empieza el flujo JPEG, que en el primer chunk se ve
claro:

```text
08 14 00 80 ff d8 ff e0 ...
```

### Canal de estado (ack) por `0x84`

- Longitud: `16` bytes
- Llega del panel, no hacia el.

El contenido es siempre el mismo:

```text
08 81 00 00 00 00 00 00 00 00 00 00 00 00 00 00
```

Los acks aparecen entre rafagas o al finalizarlas, no despues de cada chunk.

### Que se ve en un ACK y que no

El panel confirma el primer envio de cada sesion. En cambio, cuando los
cuadros llegan muy rapido (en torno a 0,05 s entre cuadro y cuadro) **el
dispositivo no devuelve ack**, ni siquiera esperando 2 s.

Eso no es un fallo: el panel ignora la confirmacion cuando le llegan mas
cuadros de los que puede procesar. Los datos se dibujan igual. Por eso el
tiempo de espera del ack se considera informativo y no interrumpe el envio.

## Formato de la imagen

El panel espera un JPEG baseline de `320 x 320`. La cabecera SOF0 lo delata:

```text
ff c0 00 11 08 01 40 01 40
```

### Regla de compatibilidad (la parte falla)

Ser un JPEG baseline de 320x320 **no basta** para que el panel lo acepte. En la
captura de `lcdd` se vieron cuatro archivos con el mismo tamano y formato
general, y el resultado fue distinto:

- `src/assets/test.jpg` -> funciona
- `out/jpegs/bursts/burst_0001/image.jpg` -> funciona
- `out/xi_small.jpg` -> funciona
- `out/xi_small_failed.jpg` -> **no funciona**

Dos conversiones de ffmpeg sobre la misma imagen de origen se comportaron de
forma distinta:

Falla:

```bash
ffmpeg -y -i out/xi.jpg -q:v 12 out/xi_small_failed.jpg
```

Funciona:

```bash
ffmpeg -y -i out/xi.jpg -frames:v 1 -c:v mjpeg -pix_fmt yuvj420p -huffman default -q:v 2 out/xi_small.jpg
```

Con `ffprobe`:

- `out/xi_small.jpg`: `mjpeg (Baseline)`, `pix_fmt=yuvj420p`
- `out/xi_small_failed.jpg`: `mjpeg (Baseline)`, `pix_fmt=yuvj444p`

El `pix_fmt` por si solo no explica nada: `src/assets/test.jpg` tambien
reporta `yuvj444p` y sin embargo funciona.

Mirando los marcadores JPEG se ven diferencias de estructura:

- El archivo que falla usa una tabla Huffman no estandar mas corta:
  `ff c4 00 92 ...`
- Sus descriptores SOF0 son:

```text
01 12 00 02 12 00 03 12 00
```

Los que funcionan usan esta disposicion:

```text
01 11 00 02 11 01 03 11 01
```

Lo que se deduce es que el panel es sensible a **la disposicion de los
marcadores, a la tabla Huffman y a los descriptores de muestreo**, no solo a
las dimensiones ni a que sea "JPEG baseline valido".

Por eso el conversor de referencia es el que usa ffmpeg con los parametros
explicitos:

```bash
ffmpeg -y -i entrada.png -frames:v 1 \
  -vf scale=320:320 -c:v mjpeg -pix_fmt yuvj420p \
  -huffman default -q:v 2 salida.jpg
```

En este proyecto ese comando es el primero que se prueba, y si la imagen
resultante no cabe en los 39 chunks se baja la calidad de forma automatica
(`-q:v 2, 3, 4, 6, 8, 10, 12`) hasta que quepa, manteniendo siempre
`mjpeg`, `yuvj420p` y `huffman default`.

## Limites practicos

- Chunks de imagen: `1024` bytes HID = 4 de cabecera + 1020 de JPEG.
- Tope: **39 chunks** (~39 KB de JPEG).
- Un JPEG de 320x320 con `-q:v 2` ocupa normalmente entre 28 y 34 KB (24-34
  chunks).
- Subir el JPEG en bruto (`--raw`) da `Image too large: ... exceeds 39
  chunks`.

## Ritmo de envio

- El panel borra la imagen si deja de recibir datos: no persiste.
- La duracion por cuadro de un GIF se saca con `ffprobe` (diferencia de
  `pts_time` entre cuadros) y se acota a `[0.05, 2.0]` s.
- A 0,05 s (20 fps) los cuadros se dibujan, aunque no llegue ack. Con GIFs
  pesados conviene 0,10 s por cuadro.
- En modo imagen fija, un init mas reenvio continuo cada 2 s mantiene la
  pantalla fija y sin parpadeos.

## Guia para quien siga investigando

- Reproducir los paquetes capturados tal cual antes de inventar paquetes
  nuevos.
- Dejar los campos sin explicar en crudo en los ficheros de trabajo.
- Comprobar la identidad del dispositivo y las longitudes esperadas antes de
  escribir nada.
- Verificar que los bytes del ack coinciden con la constante observada antes
  de automatizar reenvios.

## Verificaciones hechas en este equipo (CachyOS, LCD TUF Gaming LC III 360, VID `0b05`, PID `0x1c7b`)

Resumen de lo que se probo directamente contra el panel:

- Un paquete de 440 bytes con prefijo `12 01 00 80 64 00 00 00` abre la
  sesion.
- El init se reenvia periodicamente para que la pantalla no se duerma.
- El ack de 16 bytes `08 81 ...` llega en el primer envio de la sesion y
  desaparece en los cuadros rapidos, sin que eso afecte al dibujo.
- 39 chunks es el limite real; el reenvio del init mas una imagen estatica
  cada 2 s deja la pantalla estable.

Los comandos concretos estan en `lcdtuf/protocol.py` y `lcdtuf/imaging.py`.
