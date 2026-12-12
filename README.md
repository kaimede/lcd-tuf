# LCD TUF Gaming LC III 360 ARGB LCD - Control en Linux

Control del LCD del refrigerador ASUS TUF Gaming LC III 360 ARGB
(USB `0b05:1c7b`) desde Linux, con **interfaz grafica GTK4**, un **daemon
systemd** que mantiene la pantalla siempre encendida y la CLI original.

Funciona en cualquier distribucion de Linux con systemd: el nucleo solo usa
la libreria estandar y el kernel (`/dev/hidraw*`, `/sys`, `/proc`). Esta
probado en CachyOS.

## Como queda

| Capa | Fichero | Que hace |
|---|---|---|
| Protocolo | `lcdtuf/protocol.py` | Paquetes HID, descubrimiento del dispositivo, ack |
| Imagen | `lcdtuf/imaging.py` | Conversion a JPEG 320x320 compatible, cuadros de GIF |
| Sensores | `lcdtuf/sensors.py` | Temperaturas, CPU, memoria (solo `/proc` y `/sys`) |
| Dashboard | `lcdtuf/dashboard.py` | Tarjeta de temperaturas y barra superpuesta |
| Motor | `lcdtuf/engine.py` | Prepara y envia, reconecta solo, mantiene viva la pantalla |
| Daemon | `lcdtuf/daemon.py` | Servicio con socket UNIX de control |
| GUI | `lcdtuf/gui.py` | Panel de control GTK4 + Adwaita |
| CLI | `lcdtuf/cli.py` | `show`, `daemon`, `gui`, `status`, `stop`, `doctor` |

El nucleo no depende de la interfaz: la CLI, el daemon y la GUI comparten el
mismo motor de envio.

## Instalacion

```bash
sudo ./scripts/install.sh
```

Eso instala el servicio systemd `lcd-tuf.service` (como root, porque abrir
`/dev/hidraw*` lo requiere), lo habilita al arranque, crea el comando
`~/.local/bin/lcd-tuf`, anade el acceso "LCD TUF" al menu de aplicaciones y
prepara `config.toml` rellenando lo que falte (no hay rutas absolutas ni
nombres de usuario en el repo: todo se deduce de donde este el proyecto).

El codigo que ejecuta el servicio se instala en `/usr/lib/lcd-tuf`, propiedad
de root; la configuracion se queda en tu home. La separacion es a proposito:
aunque el servicio corra como tu usuario, el codigo no puede vivir en un
directorio que puedas escribir tu.

**El servicio no corre como root.** Se instala un grupo (`lcd-tuf`) y una
regla udev que da el panel a ese grupo; la unidad lo recibe como grupo
suplementario, asi que no tenes que meterte en el grupo ni cerrar sesion. Si
en tu maquina el grupo o la regla no funcionan, puedes volver al modo
antiguo:

```bash
sudo ./scripts/install.sh --root
```

Y si al reanudar de una suspension el panel se queda apagado (el kernel
desata las interfaces USB), hay un helper de root que lo arregla:

```bash
sudo ./scripts/install.sh --rebind-helper
```

Para ver lo que se haria sin tocar nada (no hace falta root):

```bash
./scripts/install.sh --dry-run
```

El instalador **no instala nada del sistema**: comprueba las dependencias y
te dice que paquetes faltan segun tu distro. Si prefieres tambien poder usar
el panel sin root, instala la regla udev:

```bash
sudo ./scripts/install.sh --udev
```

Para desinstalarlo:

```bash
sudo ./scripts/uninstall.sh            # y --udev si la instalaste asi
```

### Requisitos por distro

El nucleo no necesita nada externo. Esto es solo para la GUI, el dashboard y
la conversion de imagenes:

| Dependencia | Arch / CachyOS | Debian / Ubuntu | Fedora | Para que sirve |
|---|---|---|---|---|
| Python 3.11+ | `python` | `python3` | `python3` | nucleo (usa `tomllib`) |
| Pillow | `python-pillow` | `python3-pil` | `python3-pillow` | dashboard y conversion |
| tomlkit | `python-tomlkit` | `python3-tomlkit` | `python3-tomlkit` | opcional: conserva comentarios del TOML |
| PyGObject | `python-gobject` | `python3-gi` | `python3-gobject` | **obligatorio para la GUI** |
| GTK4 | `gtk4` | `gir1.2-gtk-4.0` | `gtk4` | GUI |
| libadwaita | `libadwaita` | `gir1.2-adw-1` | `libadwaita` | GUI |
| ffmpeg | `ffmpeg` | `ffmpeg` | `ffmpeg` | conversion de imagenes (Pillow hace de respaldo) |

### Compatibilidad

| Elemento | Requisito |
|---|---|
| Nucleo, daemon y CLI | Linux con systemd y Python 3.11+ |
| Interfaz grafica | GTK **4.8+** y libadwaita **1.4+** (GNOME 45+) |

Distribuciones con la GUI lista: Arch, CachyOS, Manjaro, Fedora 40+,
Ubuntu 24.04, Debian 13 y openSUSE Tumbleweed. En Debian 12 y Ubuntu 22.04
el daemon y la CLI funcionan, pero la GUI necesita libadwaita 1.4+
(comprueba con `./lcd-tuf doctor`).

### Permisos del dispositivo

El servicio corre como root, asi que no hace falta sudo para el uso normal.
Si prefieres no usar root, instala una regla udev:

```bash
echo 'SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1c7b", TAG+="uaccess"' \
  | sudo tee /etc/udev/rules.d/70-lcd-tuf.rules
sudo udevadm control --reload-rules && sudo udevadm trigger
```

## Interfaz grafica

```bash
./lcd-tuf gui
```

- Vista previa 320x320 de **lo que se esta enviando** ahora mismo.
- Modo: imagen fija, GIF animado, temperaturas o imagen con temperaturas.
- Selector de imagen/GIF, rotacion 0/90/180/270, intervalo de re-envio y
  **slider de brillo** (0-100).
- Temperaturas en vivo de CPU, GPU y NVMe.
- Estado del daemon: nodos hidraw, envios, ack, uptime.
- Botones: **Aplicar ahora**, **Pausar/Reanudar envio**, **Iniciar/Detener servicio**.

La GUI no abre el dispositivo: habla con el daemon por un socket UNIX en
`/run/lcd-tuf/control.sock` (propietario: el usuario de
`[daemon] control_user`). Si el daemon esta parado, la GUI guarda la
configuracion y muestra una vista previa local.

El acceso del menu usa un icono propio del proyecto
(`assets/lcd-tuf.svg`, pixel art 8-bit como los GIF del panel); el
instalador lo deja en el tema de iconos del sistema y del usuario.

## CLI

```bash
./lcd-tuf doctor                 # comprueba entorno, dispositivo y permisos
./lcd-tuf init                    # prepara la configuracion para esta maquina
./lcd-tuf show screen.jpg        # envia la imagen en bucle (foreground)
./lcd-tuf show --once            # envia una vez y sale
./lcd-tuf show anim.gif --gif    # reproduce un GIF
./lcd-tuf show --temps           # solo temperaturas
./lcd-tuf show foto.jpg --overlay
./lcd-tuf show foto.jpg --brightness 40
./lcd-tuf status                 # estado del daemon
./lcd-tuf stop                   # detiene el daemon
./lcd-tuf daemon                 # ejecuta el daemon en primer plano
```

Tambien funciona el script antiguo `lcd-show.py` con los mismos flags
historicos (`--gif`, `--temps`, `--overlay`, `--rotate`, `--once`, ...).

## Configuracion

Todo vive en `config.toml`. El daemon **lo recarga solo** cuando cambia en
disco (`refresh.reload_check_interval_ms`), asi que puedes editarlo con el
servidor en marcha:

```toml
basedir = "config_dir"   # base de las rutas relativas

[device]
vendor_id = 0x0b05
product_id = 0x1c7b
interface_init = 0
interface_bulk = 1

[source]
path = "./gamer.gif"       # relativa al directorio de este fichero
rotate_degrees = 180

[display]
mode = "gif"              # image | gif | temps | overlay
interval_ms = 2000        # ms entre re-envios
refresh_interval_ms = 1000 # cada cuanto se vuelve a pintar
raw = false               # envia el JPEG sin convertir
overlay_temps = true      # barra de temperaturas sobre el GIF
brightness = 100          # brillo del panel (0-100)

[dashboard]
time_format = "24h"        # 24h | 12h
temperature_unit = "celsius" # celsius | fahrenheit

[refresh]
ack_timeout_ms = 2000
retry_delay_ms = 2000
reload_check_interval_ms = 500

[daemon]
socket_path = "/run/lcd-tuf/control.sock"
preview_path = "/run/lcd-tuf/preview.png" # dentro del runtime_dir
runtime_dir = "/run/lcd-tuf"
control_user = ""         # vacio = el propietario de este fichero

[logging]
level = "info"            # debug | info | warn | error
color = true
```

El fichero **no lleva rutas absolutas**: `source.path` es relativa al
directorio del propio TOML, asi que el repositorio se puede clonar donde sea.
`control_user` vacio significa "el daemon deduce el usuario del propietario
de este fichero"; el instalador lo rellena con el usuario que instala.

La GUI escribe este fichero cuando pulsas "Aplicar ahora", y solo manda las
claves que has cambiado: lo que edites a mano mientras la ventana esta
abierta no se pierde.

## GIFs para el panel

En el repo hay dos GIFs de ejemplo: `cyber-punk.gif` y `gamer.gif` (pixel art
8-bit, 29 cuadros, 12 fps). Para usar el ultimo:

```toml
[source]
path = "./gamer.gif"
rotate_degrees = 180

[display]
mode = "gif"
```

El daemon relee el GIF cada vez que cambia la configuracion, asi que no hace
falta reiniciar el servicio para cambiar de GIF.

Antes de poner un GIF en el panel conviene comprobar que cada cuadro cabe en
los 39 chunks del LCD y que los tiempos estan dentro de rango:

```bash
python3 scripts/check-gif.py gamer.gif --overlay
```

El pipeline para generar uno nuevo (arte base -> cuadros -> GIF) y sus limites
estan en [docs/gif-gamer.md](docs/gif-gamer.md).

## Recuperacion automatica

El daemon esta pensado para que no haya que tocar nada a mano:

- Si desenchufas el refrigerador o se cuelga, reconecta solo cuando vuelve.
- Tras un suspend/resume, el kernel puede dejar las interfaces HID sin driver y
  los nodos `hidraw` desaparecen. El daemon lo detecta y **re-ata las
  interfaces al driver `usbhid` por su cuenta** (por eso corre como root).
- Si editas `config.toml` a mano, lo recarga sin reiniciar el servicio.
- Si el TOML tiene un error de sintaxis, conserva la configuracion anterior y
  avisa en el journal en vez de quedarse sin imagen.

## Como funciona

- Se envia un paquete de "sesion" de 440 bytes (interfaz 0). Hay que
  reenviarlo al inicio de cada ciclo para que la pantalla no "se duerma".
- Ese mismo paquete lleva el **brillo** en su byte 4 (0-100), asi que se puede
  cambiar en caliente sin reiniciar nada.
- La imagen se convierte a JPEG 320x320 (marca conocida como compatible) y se
  parte en paquetes HID de 1024 bytes (cabecera de 4 bytes + datos, interfaz 1).
- La pantalla se borra si no recibe datos: por eso el daemon re-envia la
  imagen de forma continua (por defecto cada 2 s).
- El daemon reconecta solo si el refrigerador se desconecta o se re-enumera.

## Requisitos

- Python 3.11+ (usa `tomllib`), sin dependencias de terceros en el nucleo.
- `ffmpeg` y `ffprobe` para convertir imagenes (Pillow es el respaldo si
  falta ffmpeg, pero el encoder de referencia es ffmpeg: ver
  `docs/protocol.md`).
- Pillow para el dashboard y la vista previa.
- tomlkit (opcional) para que el daemon conserve los comentarios y
  el formato al reescribir `config.toml`. Sin el, funciona igual pero el
  fichero se regenera sin comentarios.
- PyGObject, GTK4 y libadwaita para la interfaz grafica.

Los nombres de paquete exactos estan en
[Requisitos por distro](#requisitos-por-distro) y `./lcd-tuf doctor` te dice
que falta en tu maquina.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

## Documentacion

- [`docs/protocol.md`](docs/protocol.md): el protocolo USB del panel, los
  hechos verificados en hardware y el comando de ffmpeg que produce un JPEG
  compatible.
- [`docs/servicio.md`](docs/servicio.md): como esta organizado el daemon, su
  contrato de configuracion y las reglas de troceado.
- [`docs/TROUBLESHOOTING.md`](docs/TROUBLESHOOTING.md): problemas reales
  encontrados y como se resolvieron.
- [`docs/README-lcdd.md`](docs/README-lcdd.md): de donde viene el
  conocimiento del protocolo y que parte es reimplementacion propia.

## Hardware compatible

| Panel | VID:PID | Estado |
|---|---|---|
| ASUS TUF Gaming LC III 360 ARGB **LCD** | `0b05:1c7b` | **Probado en hardware real** |
| ASUS TUF Gaming LC III 360 ARGB (sin LCD) | `0b05:1c7b` | Sin panel que controlar |
| ASUS TUF Gaming LC III 360 ARGB **LCD White** | `0b05:1c7b` | Mismo protocolo |

El panel es el del ASUS TUF Gaming LC III 360 ARGB con pantalla LCD (2,8").
El PID `0x1c7b` corresponde a este modelo; las capturas publicadas por la
comunidad usaban `0x1ca9`, que es el mismo protocolo sobre otra variante.

Si tienes otro panel de ASUS y te funciona, abre un issue con tu
`VID:PID` (`lsusb`).

## Estado del soporte en Linux

- `liquidctl` **no soporta todavia** el LCD de este modelo: su documentacion
  lista la pantalla de los ASUS Ryujin III como "not yet supported" y hay un
  issue abierto pidiendo soporte para este panel exacto
  ([liquidctl#936](https://github.com/liquidctl/liquidctl/issues/936)).
- [`usb-rea`](https://github.com/emirmrkaljevic/usb-rea) tiene un caso de
  estudio de este dispositivo a partir de una captura USBPcap real.
- [`lcdd`](https://github.com/BeiyanYunyi/lcdd) documento el protocolo por
  primera vez, pero esta bajo AGPL-3.0 y parece abandonado (ultimo commit en
  septiembre de 2026).

Este proyecto es una implementacion independiente y completa de ese mismo
protocolo: daemon, GUI, dashboard de temperaturas y control de brillo.

## Reconocimiento

Este proyecto no seria posible sin el trabajo de la comunidad que hizo
publico el protocolo:

- **BeiyanYunyi** — [`lcdd`](https://github.com/BeiyanYunyi/lcdd): el paquete
  de sesion de 440 bytes, las cabeceras de los chunks, la constante del ack y
  el comando de ffmpeg que produce un JPEG compatible.
- **emirmrkaljevic** — [`usb-rea`](https://github.com/emirmrkaljevic/usb-rea):
  el caso de estudio con una captura real de este panel, del que sale el
  detalle de que el byte 4 del paquete de sesion es el **brillo**.
- **Flying-Flat** — el issue #936 de liquidctl, con capturas USBPcap propias y
  un prototipo en Rust.

- El runtime es una reimplementacion propia en Python, no un fork ni binario
  compilado de `lcdd`.
- De `lcdd` solo se reutiliza el conocimiento factual del protocolo, no
  codigo. Los documentos de `docs/` estan reescritos desde cero.
- ASUS y toda la parte del protocolo son de sus respectivos autores.

## Licencia

AGPL-3.0. Ver [LICENSE](LICENSE).

Se eligio AGPL-3.0 y no MIT para quedar alineado con el upstream
[`lcdd`](https://github.com/BeiyanYunyi/lcdd), del que procede el conocimiento
factual del protocolo, y para que cualquier proyecto que se apoye en este
codigo tenga que mantener la misma licencia.

Copyright (C) 2026 Luis.

## Nota sobre marcas

ASUS, TUF Gaming, LC III 360 ARGB y Aura son marcas registradas o
propiedad de ASUSTeK Computer Inc. y sus filiales. Este proyecto es un
software independiente y sin relacion con ASUS: no esta afiliado, autorizado,
validado ni respaldado por ASUS. El uso de los nombres de productos es
meramente descriptivo, para indicar el hardware al que aplica el software.
