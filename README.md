# LCD TUF Gaming LC III 360 ARGB LCD - Control en CachyOS

Control del LCD del refrigerador ASUS TUF Gaming LC III 360 ARGB
(USB `0b05:1c7b`) desde Linux, con **interfaz grafica GTK4**, un **daemon
systemd** que mantiene la pantalla siempre encendida y la CLI original.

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
`/dev/hidraw*` lo requiere), lo habilita al arranque y añade el acceso
"LCD TUF" al menu de aplicaciones.

Para desinstalarlo:

```bash
sudo ./scripts/uninstall.sh
```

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
- Selector de imagen/GIF, rotacion 0/90/180/270 e intervalo de re-envio.
- Temperaturas en vivo de CPU, GPU y NVMe.
- Estado del daemon: nodos hidraw, envios, ack, uptime.
- Botones: **Aplicar ahora**, **Pausar/Reanudar envio**, **Iniciar/Detener servicio**.

La GUI no abre el dispositivo: habla con el daemon por un socket UNIX en
`/run/lcd-tuf/control.sock` (propietario: el usuario de
`[daemon] control_user`). Si el daemon esta parado, la GUI guarda la
configuracion y muestra una vista previa local.

## CLI

```bash
./lcd-tuf doctor                 # comprueba entorno, dispositivo y permisos
./lcd-tuf show screen.jpg        # envia la imagen en bucle (foreground)
./lcd-tuf show --once            # envia una vez y sale
./lcd-tuf show anim.gif --gif    # reproduce un GIF
./lcd-tuf show --temps           # solo temperaturas
./lcd-tuf show foto.jpg --overlay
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
path = "./screen.jpg"
rotate_degrees = 0

[display]
mode = "image"             # image | gif | temps | overlay
interval_ms = 2000         # ms entre re-envios
refresh_interval_ms = 1000 # cada cuanto se vuelve a pintar
raw = false

[dashboard]
time_format = "24h"        # 24h | 12h
temperature_unit = "celsius" # celsius | fahrenheit

[refresh]
ack_timeout_ms = 2000
retry_delay_ms = 2000
reload_check_interval_ms = 500

[daemon]
socket_path = "/run/lcd-tuf/control.sock"
control_user = "luis"      # quien puede hablar con el socket

[logging]
level = "info"            # debug | info | warn | error
```

La GUI escribe este fichero cuando pulsas "Aplicar ahora".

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
- `python-pillow` para el dashboard y la vista previa.
- `python-tomlkit` (opcional) para que el daemon conserve los comentarios y
  el formato al reescribir `config.toml`. Sin el, funciona igual pero el
  fichero se regenera sin comentarios.
- `gtk4` y `libadwaita` para la interfaz grafica.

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

## Reconocimiento

Este proyecto no seria posible sin el trabajo de **BeiyanYunyi** y su
repositorio [`lcdd`](https://github.com/BeiyanYunyi/lcdd), que invertio el
protocolo USB de la pantalla (paquetes HID, init de 440 bytes, ack de 16
bytes, JPEG 320x320) mediante capturas del software de ASUS.

- El runtime es una reimplementacion propia en Python, no un fork ni binario
  compilado de `lcdd`.
- De `lcdd` solo se reutiliza el conocimiento factual del protocolo. Los
  documentos de `docs/` estan reescritos desde cero, con las mismas
  observaciones tecnicas y su reconocimiento.
- El repositorio `lcdd` fue eliminado tras documentar el protocolo; no se
  ejecuto codigo de terceros en ningun momento.
- ASUS y toda la parte del protocolo son de sus respectivos autores.

## Licencia

MIT. Ver [LICENSE](LICENSE).

## Nota sobre marcas

ASUS, TUF Gaming, LC III 360 ARGB y Aura son marcas registradas o
propiedad de ASUSTeK Computer Inc. y sus filiales. Este proyecto es un
software independiente y sin relacion con ASUS: no esta afiliado, autorizado,
validado ni respaldado por ASUS. El uso de los nombres de productos es
meramente descriptivo, para indicar el hardware al que aplica el software.
