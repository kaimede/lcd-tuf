# Diseno del servicio

Este documento describe como esta organizado el servicio que mantiene el
panel LCD encendido: que contrato cumple, como se encapsula el protocolo y
que reglas sigue.

La idea de fondo es la misma que guio el diseno original del proyecto
[`lcdd`](https://github.com/BeiyanYunyi/lcdd) (credito en
[README-lcdd.md](README-lcdd.md)), pero la implementacion es propia y esta
escrita en Python: aqui no hay ni codigo en Rust ni un servicio compilado.

## Objetivo

Un proceso de larga duracion que:

- carga una imagen (o un GIF) desde disco
- opcionalmente pinta encima un panel con temperaturas
- la trocea y la envia por el protocolo HID inversionado
- la reenvia de forma continua porque el panel no persiste la imagen
- recarga el archivo y la configuracion solo cuando cambian
- se reconecta solo si el refrigerador se desconecta o se reenumera

## Hechos del protocolo que el servicio da por ciertos

Estos son los unicos detalles del protocolo que el servicio trata como
requisitos duros. El resto se documenta en [protocol.md](protocol.md).

### Identidad del dispositivo

- `VID:PID = 0x0b05:0x1c7b` (este panel; el de las capturas era `0x1ca9`)
- Interfaz HID `0`: canal de sesion
- Interfaz HID `1`: canal de imagen y de ack

### Paquete de sesion (init)

- `440` bytes, prefijo `12 01 00 80 64 00 00 00`, resto a cero
- El byte 4 (`0x64`) es el **brillo en porcentaje**; se puede cambiar a
  cualquier valor de 0 a 100
- Se reenvia al inicio de cada ciclo, no solo una vez: el panel se duerme si
  deja de recibirlo

### Envio de imagen

- Escrituras HID de `1024` bytes: 4 de cabecera + 1020 de JPEG
- Cabecera del primer chunk: `08 <n> 00 80`, con `n` = numero de chunks
- Cabeceras de continuacion: `08 <i> 00 00`, con `i` de 1 a `n - 1`
- JPEG baseline de `320x320` ya convertido a formato compatible

### Ack

- `16` bytes, constante:

```text
08 81 00 00 00 00 00 00 00 00 00 00 00 00 00 00
```

- Llega tras una rafaga, no tras cada chunk
- En modo rapido puede no llegar nunca; el timeout se trata como informativo

## Reglas de troceado

El servicio no depende de ningun fichero de manifiesto generado por otra
herramienta: sintetiza los chunks directamente desde los bytes del JPEG.

- Cada chunk mide exactamente `1024` bytes
- `1020` bytes de capacidad util por chunk
- `chunk_count = ceil(len(jpeg) / 1020)`
- El ultimo chunk se rellena con ceros hasta `1024`
- Si el JPEG necesita mas de 39 chunks, se rechaza con un error claro en vez
  de inventar un comportamiento

El limite de 39 chunks (~39 KB) es el real del panel, medido contra el
dispositivo.

## Comportamiento del servicio

### Arranque

- Lee `config.toml` desde el directorio del repositorio o desde la ruta que
  se le pase
- Si el TOML tiene un error de sintaxis, **conserva la configuracion
  anterior** y avisa en el journal en vez de quedarse sin imagen
- Busca el dispositivo; si no esta, reintenta cada `refresh.retry_delay_ms`
- Abre las dos interfaces HID

### Estado estacionario

- Envia el paquete de sesion al abrir la conexion y al inicio de cada ciclo
- Prepara el frame (imagen fija, cuadro de GIF o dashboard) y lo envia
- Espera el ack con `refresh.ack_timeout_ms`, pero un timeout no detiene el
  envio
- Reenvia el frame cada `display.interval_ms` porque el panel borra lo que
  no se refresca
- Vuelve a pintar el dashboard cada `display.refresh_interval_ms` en modo
  temperaturas

### Manejo de fallos

Si falla el descubrimiento, la apertura, la escritura o la lectura del ack:

- avisa por el log
- suelta la sesion actual
- espera `refresh.retry_delay_ms`
- vuelve a buscar el dispositivo y a abrirlo
- manda el init otra vez
- restaura el ultimo frame valido

Un error al preparar el contenido (imagen que no se puede leer, GIF roto)
**no corta el ciclo**: se conserva el ultimo frame valido y se sigue
enviando.

### Apagado

Con `SIGINT` o `SIGTERM`:

- deja de programar envios nuevos
- cierra los descriptores limpiamente
- sale sin panic

## Contrato de configuracion

Todo se configura desde `config.toml`.

```toml
basedir = "config_dir"   # base de las rutas relativas

[device]
vendor_id = 0x0b05
product_id = 0x1c7b
interface_init = 0
interface_bulk = 1

[logging]
level = "info"           # debug | info | warn | error
color = true

[source]
path = "./screen.jpg"
rotate_degrees = 0       # 0 | 90 | 180 | 270

[display]
mode = "image"           # image | gif | temps | overlay
interval_ms = 2000
refresh_interval_ms = 1000
raw = false
overlay_temps = true
brightness = 100

[dashboard]
time_format = "24h"        # 24h | 12h
temperature_unit = "celsius"  # celsius | fahrenheit

[refresh]
ack_timeout_ms = 2000
retry_delay_ms = 2000
reload_check_interval_ms = 500

[daemon]
socket_path = "/run/lcd-tuf/control.sock"
preview_path = "/run/lcd-tuf/preview.png"
runtime_dir = "/run/lcd-tuf"
control_user = ""
```

Semantica:

- `basedir = "config_dir"` resuelve las rutas relativas desde el directorio
  del propio `config.toml`; `"cwd"` las resuelve desde el directorio de
  trabajo del proceso; cualquier otro valor debe ser una ruta absoluta
- `source.path` es la imagen o GIF de fondo
- `rotate_degrees` se aplica una sola vez, al frame completo, justo antes de
  enviarlo
- `display.brightness` va de 0 a 100 y se aplica en caliente: al cambiarlo se
  reenvia el paquete de sesion con el byte 4 actualizado, sin tocar el
  contenido que se esta mostrando
- `refresh.interval_ms = 0` significa bucle continuo sin pausa
- `daemon.control_user` decide quien puede hablar con el socket de control.
  Si se deja vacio, el daemon deduce el usuario del propietario del propio
  `config.toml` (asi el mismo repositorio sirve en cualquier maquina); si
  tampoco hay un usuario util, el socket se queda en 0600, nunca accesible
  para cualquiera

## Con que usuario corre

Por defecto **el daemon corre como el usuario que instala**, no como root:

- El acceso al panel (`/dev/hidraw*`) viene de una regla udev que da el
  dispositivo al grupo `lcd-tuf`; la unidad declara ese grupo como
  suplementario, asi que el usuario no tiene que pertenecer a el ni cerrar
  sesion.
- El codigo del servicio vive en `/usr/lib/lcd-tuf`, propiedad de root: el
  daemon no ejecuta nada que un usuario pueda escribir.
- La configuracion sigue en el home del usuario, y la escribe el propio
  daemon (que corre como el usuario) cuando la GUI manda un `apply`.

Lo unico que queda como root es la instalacion (copiar el codigo, crear el
grupo, escribir la regla udev y la unidad) y, si hace falta, un helper de
root que re-ata el USB al reanudar de una suspension.

El modo root se conserva con `scripts/install.sh --root`, para las maquinas
donde el grupo o la regla udev no funcionen.

El daemon **reloada solo** el TOML (comprobando cada
`refresh.reload_check_interval_ms`) y aplica en caliente los cambios de
nivel de log, modo, ruta y rotacion.

## Estructura interna

### Protocolo (`lcdtuf/protocol.py`)

- Descubre el dispositivo por `VID:PID` usando `/sys` y `/dev`
- Empaqueta y desempaqueta los chunks con sus cabeceras
- Lee el ack y compara con la constante conocida
- Re-ata las interfaces al driver `usbhid` si el kernel las deja sin driver
  tras un suspend/resume

### Motor (`lcdtuf/engine.py`)

- Prepara el frame segun el modo
- Convierte a JPEG compatible, bajando la calidad si no cabe en 39 chunks
- Envia, espera el ack y reintenta
- Mantiene vivo el panel reenviando el init y la imagen

### Daemon (`lcdtuf/daemon.py`)

- Escucha en un socket UNIX de control
- Acepta `apply`, `status`, `pause`, `resume`, `stop`
- Escribe una vista previa en `/run/lcd-tuf/preview.png`
- Es lo unico que abre el dispositivo

### Interfaz (`lcdtuf/gui.py`)

- Panel GTK4 + Adwaita
- Habla con el daemon por el socket; nunca abre `/dev/hidraw*`
- Si el daemon esta parado, guarda la configuracion y enseña una vista
  previa local

## Criterios de aceptacion

El servicio se considera funcionando cuando:

- arranca con un `config.toml` valido y encuentra el panel
- la imagen aparece en el LCD
- sigue visible sin parpadeos mientras el servicio esta vivo
- recarga el archivo y el TOML cuando cambian, sin reiniciar
- se recupera solo tras desconectar y enchufar el refrigerador
- sale limpio con `Ctrl+C` o con `systemctl stop`
