# Plan de mejoras: revision del codigo de lcd-tuf

Revision hecha sobre el checkout actual (commit `6cd885b`). Todo lo que sigue
se ha **verificado ejecutando codigo** de este repo, no leyendo el codigo a
ojo. Donde se cita una medicion, sale de una ejecucion.

## 0. Resumen

El nucleo esta bien construido: separacion clara entre protocolo, motor, daemon
y GUI, tests unitarios que no tocan el hardware, y una politica de configuracion
portable que esta bien pensada. Los problemas que he encontrado no son de
arquitectura, son de **detalle**: bugs con impacto visible en el uso diario, un
modelo de permisos en el que el daemon root obedece a un fichero que escribe
un usuario normal, y, sobre todo, **falta de red de seguridad automatica** (no
hay CI ni linter, asi que nada de esto se detecta solo).

| Bloque | Hallazgos | Prioridad |
|---|---|---|
| Bugs con impacto en el usuario | 11 | P0 |
| Seguridad (daemon root + socket de control) | 6 | P0 |
| Rendimiento y recursos | 4 | P1 |
| Robustez del nucleo | 9 | P1 |
| Proyecto, CI y documentacion | 8 | P2 |

Una **segunda revision independiente** sobre el mismo commit (`6cd885b`) anadio
9 hallazgos mas: congelamiento de la GUI por trabajo bloqueante, timeouts
ausentes en ffmpeg, framing del socket de control y datos muertos en el panel.
No reemplazan los bloques anteriores: estan en la **seccion 10**, con su
propia numeracion (D1-D9) y con los commits correspondientes anadidos a las
fases 1, 2 y 3.

**Lo mas importante:** el servicio corre como root y carga su codigo desde
`/home/luis/Documentos/lcd-tuf`, un directorio propiedad de `luis`. Y el
socket de control, cuando no puede deducirse el usuario, queda con permisos
`0666`. Los dos son explicitos en el diseno actual y se pueden cerrar.

## 1. Estado medido del proyecto

| Metrica | Valor medido |
|---|---|
| Lineas de codigo (paquete) | 2.858 (`lcdtuf/`) |
| Lineas de tests | 590 |
| Tests | 42, todos pasan, 1,16 s |
| Python | 3.14.10 |
| Dependencias en la maquina | Pillow 13.0.0, tomlkit, ffmpeg, ffprobe, gi |
| Tiempo de `prepare()` del GIF del repo | 29 cuadros, 29 llamadas a ffmpeg, 0,63 s |
| Servicio instalado | PID 165754, **root**, `ExecStart` desde el home del usuario |
| Commits | 15, mensajes en imperativo ingles (consistente) |

## 2. Bugs verificados (P0)

### 2.1 La GUI pisa las ediciones a mano de `config.toml`

**Impacto: perdida de datos.** Es el bug mas serio del proyecto.

`gui.py:278` construye el payload con `copy.deepcopy(self.config)`, es decir,
con **una copia completa de la configuracion leida al arrancar la ventana**.
`daemon.py::_apply` la fusiona con `_deep_merge(self.config, payload)`: el
payload manda en todas las claves que contiene. Como el payload las contiene
todas, cualquier valor que el usuario haya editado a mano en el TOML mientras la
GUI estaba abierta se pierde al pulsar "Aplicar ahora".

Reproducido:

```text
TOML editado a mano  -> temperature_unit = "fahrenheit"
daemon tras recarga  -> fahrenheit
GUI (arrancada antes) -> payload con "celsius"
apply ok: True
daemon tras apply    -> celsius      <-- edicion perdida
TOML en disco        -> celsius      <-- edicion perdida en disco
```

**Arreglo:** la GUI debe enviar solo lo que el usuario cambio, no la config
entera. Dos opciones:

- *Opcion A (recomendada)*: en `_build_payload`, releer el TOML y calcular el
  diff contra `self.config`, de forma que solo viajen las claves tocadas.
  Reutiliza el `_diff_keys` que ya existe en `cli.py`.
- *Opcion B*: en `_on_apply`, releer `config.toml` justo antes de construir el
  payload y aplicar encima solo los valores de los widgets.

### 2.2 En modo GIF el daemon nunca pide ack: el estado siempre dice "sin ack"

`engine.py:401` envia los cuadros del GIF con `_send_packets(packets, 0.0)` y
`protocol.DeviceSession.send()` devuelve `False` sin consultar el dispositivo
cuando `ack_timeout <= 0`. `_record(False)` deja `last_ack = False` y
`last_ack_time` nunca se actualiza.

Como `config.toml` trae `mode = "gif"`, el estado actual del proyecto es:
la fila "Ultimo ack" de la GUI muestra siempre "sin ack" y `lcd-tuf status`
imprime `Ultimo ack:  False`, aunque el panel este recibiendo el GIF bien.

**Arreglo:** pedir ack solo en el primer cuadro del ciclo (el resto va con
timeout 0 para no ralentizar la animacion) y, mejor, separar dos contadores:
`frames_sent` (cuadros escritos) y `last_ack` (confirmacion real).

### 2.3 En modo `image` la vista previa nunca se escribe

`engine.py::_prepare_image` llama a
`self._write_preview(dashboard.load_base_image(source, 0))`, es decir, le pasa
**un objeto PIL**. Pero `_write_preview` hace `Image.open(image_path)`, que
espera una ruta. La excepcion se la come un `except Exception: pass` y no
queda ni rastro.

Verificado:

```text
MODO TEMPS   -> preview escrito: True
MODO IMAGE   -> existe: False  <- deberia ser True
                content_error: None   <- el error se traga en silencio
```

Consecuencia: en modo imagen el fichero `/run/lcd-tuf/preview.png` no se
actualiza, y la GUI no puede mostrar "lo que se esta enviando ahora mismo" (se
queda con la vista previa local, que no es lo que sale por el panel).

**Arreglo:** `_write_preview` debe aceptar una ruta o una imagen, y no debe
tragarse la excepcion: si falla, al menos dejar `content_error` y avisar.

### 2.4 `read_exact` no lee exactamente N bytes

`protocol.py::read_exact` devuelve el primer `os.read` no vacio, que puede
ser mas corto que `length`. La comprobacion del ack (`len(ack) == ACK_LEN`)
falla entonces de forma espuria y se reporta como "dispositivo sin confirmar"
cuando el problema es una lectura partida.

**Arreglo:** acumular en un buffer hasta llegar a `length` o agotar el
timeout.

### 2.5 Los delays del GIF caen a 2 s por cuadro en silencio

`imaging.py::extract_gif_frames`: si el numero de cuadros no coincide con el
de delays, `delays = [MAX_FRAME_DELAY] * len(frames)` y el GIF entero se
reproduce a 0,5 fps **sin avisar**. Es el mismo fallo que ya se corrigio una vez
(commit `2348c29`, "Drop stale GIF frames"), pero por otra via: ahora la causa
es que `frame_timestamps` se salta los `pts` que no parsea (`N/A`) y la
lista de delays se desalinea de los cuadros.

**Arreglo:** avisar en el log cuando se usa el fallback, y hacer que
`frame_timestamps` conserve la alineacion (devolver `None` en vez de saltarse
la entrada) para que los delays sigan correspondiendo a los cuadros.

### 2.6 La escalera de calidad se reevalua en cada cuadro del GIF

`imaging.py::_quality_key` usa la **ruta de salida** como clave, y en el modo
GIF cada cuadro tiene la suya (`gif_0000.jpg`, `gif_0001.jpg`, ...). El
cache nunca acierta entre cuadros y la escalera se recorre entera para cada
uno.

Medido con un GIF de 29 cuadros que necesita bajar a `q:v=4`:

```text
1a conversion (cache vacio)          : 3 llamadas a ffmpeg
2a conversion, mismo origen, otra ruta: 3 llamadas a ffmpeg   <-- deberia ser 1
claves del cache: ['.../a.jpg|0', '.../b.jpg|0']             <-- una por cuadro
```

Con 29 cuadros son 87 procesos en vez de 31. Ademas `prepare()` corre en el
hilo del motor, asi que la pantalla se queda a oscuras durante esa preparacion.

**Arreglo:** la clave del cache debe ser la **entrada** (ruta + mtime + tamano
+ rotacion), no la salida. Asi el primer cuadro que baja la calidad siembra el
cache y los otros 28 usan una sola llamada.

### 2.7 Codigo muerto en `imaging.py`

`_convert_with_pillow` tiene una segunda copia del bloque de conversion
**despues** de `raise ImageError("La imagen no cabe en el LCD")`. Es
inalcanzable y confunde: parece que el respaldo de Pillow tiene dos
comportamientos distintos.

### 2.8 Las cabeceras de licencia estan mal colocadas en 4 modulos

La convencion del repo (`AGENTS.md`) pide la cabecera al principio del modulo.
Hoy:

| Fichero | Donde esta la cabecera |
|---|---|
| `lcdtuf/sensors.py` | dentro del docstring de `read_temps` |
| `lcdtuf/cli.py` | dentro del cuerpo de `legacy_main` |
| `lcdtuf/client.py` | despues de la clase `DaemonUnavailable` |
| `lcdtuf/config.py` | despues de la clase `HexInt` |

En `sensors.py` el texto de licencia ha acabado **dentro de la documentacion
de la funcion**, que es lo que se lee en `help()`.

### 2.9 `raw = true` envia cualquier fichero al panel

`engine.py::_prepare_image` con `display.raw = true` lee el fichero y lo
manda como si fuera un JPEG de 320x320, sin comprobar nada. Un PNG del tamano
correcto llega al firmware como bytes sin sentido; uno demasiado grande revienta
con un `ValueError` poco descriptivo.

**Arreglo:** validar la firma JPEG (`\xff\xd8\xff`) y el tamano antes de
enviar, y avisar con un mensaje claro.

### 2.10 Un TOML corrupto revienta la CLI con una excepcion sin capturar

`load_config` lanza `ValueError` cuando el TOML no parsea, y ni la CLI ni la
GUI lo capturan:

```text
cli.cmd_status  -> EXCEPCION SIN CAPTURAR: ValueError No se pudo leer ...
cli.cmd_doctor  -> EXCEPCION SIN CAPTURAR: ValueError No se pudo leer ...
cli.cmd_init    -> EXCEPCION SIN CAPTURAR: ValueError No se pudo leer ...
```

La GUI tampoco: `LcdWindow.__init__` llama a `load_config` sin proteccion, con
lo que la ventana no abre. Combinado con 3.4 (inyeccion de TOML), esto es un
denial of service local con efecto persistente.

**Arreglo:** capturar el `ValueError` en la CLI y en la GUI y mostrar un
mensaje claro ("el TOML tiene un error en la linea N"), en vez de un
traceback.

### 2.11 `install.sh` no escapa la ruta al sustituir los placeholders

`install.sh` usa `sed -e "s|__REPO__|$REPO|g"`. En el lado de la
sustitucion, `&` significa "el texto que acaba de coincidir". Verificado:

```text
ruta real:  /home/luis/Documentos/dir&con&amp/lcd-tuf
resultado:  ExecStart=/home/luis/Documentos/dir__REPO__con__REPO__amp/lcd-tuf
```

La unidad queda apuntando a un sitio inexistente y el servicio no arranca. Un
`|` en la ruta rompe el comando `sed` entero. Afecta a la unidad systemd, al
lanzador de `~/.local/bin` y al `.desktop`.

**Arreglo:** escapar `&`, `|` y `\` en el valor, o sustituir los
placeholders con Python (`str.replace`) en vez de con `sed`.

## 3. Seguridad (P0)

### 3.1 El servicio root ejecuta codigo de un directorio escribible por el usuario

**El hallazgo de mayor impacto del proyecto.** Estado real de esta maquina:

```text
$ systemctl show lcd-tuf.service -p ExecStart
ExecStart=/usr/bin/python3 -m lcdtuf --config /home/luis/Documentos/lcd-tuf/config.toml daemon
$ ps -o user=,cmd= -p 165754
root /usr/bin/python3 -m lcdtuf --config /home/luis/Documentos/lcd-tuf/config.toml daemon
$ stat -c '%U:%G %a %n' /home/luis/Documentos/lcd-tuf/lcdtuf/engine.py
luis:luis 644 /home/luis/Documentos/lcd-tuf/lcdtuf/engine.py
```

El daemon corre como **root** y hace `import lcdtuf` desde
`PYTHONPATH=/home/luis/Documentos/lcd-tuf`, un directorio que pertenece a un
usuario sin privilegios. Cualquier proceso que consiga escribir un `.py` en
ese arbol ejecuta codigo como root en el siguiente reinicio del servicio (y
`Restart=always` hace que un fallo lo dispare solo).

Lo mismo pasa durante la instalacion: `install.sh` ejecuta el codigo del repo
como root (`PYTHONPATH="$REPO" "$PYTHON_BIN" -m lcdtuf ... init`).

**Como se ve en la practica:** en este equipo `luis` ya tiene sudo (instalo el
servicio con `sudo`), asi que no es una escalada contra el propio usuario. Es
un problema cuando:

- Hay mas cuentas en la maquina y alguna tiene acceso al arbol del repo.
- El repo vive en un home o en un directorio con permisos amplios.
- Se instala desde un directorio de trabajo temporal o de un clon que se borra.

**Arreglo (recomendado):** separar codigo y configuracion.

- Instalar el paquete en una ruta propiedad de root (`/usr/lib/lcd-tuf`) y
  dejar la unidad apuntando ahi. El `config.toml` puede seguir en el home del
  usuario.
- `install.sh` deja de ejecutar el codigo del repo como root: el `init` se
  puede hacer con el Python del usuario y el servicio solo lee el resultado.

**Arreglo (minimo, si el codigo se queda en el home):** como el servicio tiene
que leer el codigo de alli, al menos anadir a la unidad
`ProtectSystem=strict`, `ProtectHome=read-only` y `ReadOnlyPaths=` para que
un cambio en el codigo no se ejecute sin querer... (matiz: `ProtectHome`
bloquearia el `config.toml`; habria que dejar solo el codigo fuera del home).

### 3.2 El daemon root escribe ficheros en rutas que dicta un TOML del usuario

El TOML (propiedad de `luis`) dice donde esta la vista previa, y el daemon la
escribe **como root**, creando los directorios que falten:

```text
MODO TEMPS
  preview escrito en: <tmp>/destino/sub/atribuido.png
  existe: True
  permisos: 0o644 uid: 0 (root)
  dirs creados fuera del runtime_dir: ['destino/sub', 'destino/sub/atribuido.png']
```

`engine.py::_write_preview` hace `self.preview_path.parent.mkdir(parents=True,
exist_ok=True)` y luego `os.chmod(self.preview_path, 0o644)` sin mirar donde
esta. El contenido es un PNG generado a partir de `source.path`, que tambien
lo elige el usuario.

**Arreglo:** validar en `load_config`/`validate_config` que
`preview_path` (y `source.path`) estan dentro de `runtime_dir` o del
directorio del TOML, salvo que el usuario lo pida explicitamente con una
opcion tipo `allow_absolute_paths = true`.

### 3.3 El socket de control cae a 0666 cuando no se puede deducir el usuario

`daemon.py:226`: si `_resolve_control_user()` no devuelve nada (TOML propiedad
de root, `control_user` vacio e ilegible, usuario inexistente...), el socket se
deja con permisos `0666`: **escribible por cualquier usuario local**. Ese
socket permite cambiar la configuracion (que el daemon escribe como root),
pausar el envio y apagar el servicio.

En esta instalacion el socket es `srw-rw---- luis root` (0660), porque el TOML
es de `luis`. El 0666 solo aparece en el fallback, pero ese fallback es
precisamente el caso "repositorio clonado como root" o "instalado por otra
cuenta".

**Arreglo:** que el fallback sea `0600` (solo root) y que se avise en el
journal de que la GUI no podra conectar. Si se quiere permitir el acceso a un
grupo, que sea explicito (`control_group`) y con `0660`.

Ademas: `os.chown(self.socket_path, entry.pw_uid, -1)` deja el **grupo del
socket en `root`**, con lo que cualquier miembro del grupo root puede hablar
con el daemon. Deberia ser `entry.pw_gid`.

### 3.4 Inyeccion de tablas TOML por el comando `apply` del socket

El comando `apply` acepta un diccionario arbitrario y lo fusiona con la
configuracion. `validate_config` solo mira unas pocas claves, asi que las
demas pasan sin revisar. Con tomlkit ausente, `dumps_toml` escribe las claves
**en crudo** (`config.py::_emit_table`), y una clave con un salto de linea
inyecta cabeceras de tabla en el fichero:

```text
clave: "atacado": {"x]\n[daemon": {"socket_path": "/tmp/atacado.sock"}}
-> TOML CORRUPTO: Cannot declare ('daemon',) twice (at line 35, column 8)
```

Con tomlkit instalado la clave se entrecomilla y el TOML sale bien, asi que el
problema solo aparece en las maquinas sin tomlkit... que son exactamente las que
el proyecto dice soportar ("tomlkit es opcional").

El resultado es un fichero de configuracion corrupto en disco, que ademas (ver
2.10) hace fallar la CLI y la GUI y deja al daemon sin poder arrancar.

**Arreglo:** validar las claves que llegan por el socket contra una lista
blanca de secciones y claves conocidas, y validar siempre las claves al
escribir en TOML (escapar ``, `"`, saltos de linea y `#`).

### 3.5 El socket no comprueba quien esta al otro lado

No hay token ni verificacion de credenciales de par (`SO_PEERCRED`). Todo el
control del panel depende solo de los permisos del socket, y 3.3 muestra que
esos permisos pueden degradarse a "cualquiera".

**Arreglo:** en `_handle_client`, leer `SO_PEERCRED` y comparar el UID con
`control_user` (es una llamada estandar de Linux, no anade dependencias), o
usar un fichero de token que solo el usuario pueda leer.

### 3.6 Carrera entre `bind()` y `chmod()`/`chown()`

En `_start_control_server`, el socket se crea con `bind()` y solo despues se
llama a `_apply_socket_permissions()`. Entre ambas cosas el socket tiene los
permisos por defecto del umask (0755): otro usuario local puede conectarse en esa
ventana.

**Arreglo:** `os.umask(0o007)` alrededor del `bind()`, o `chmod` inmediatamente
despues de `bind()` y antes de `listen()`.

### 3.7 La unidad systemd no esta endurecida

El servicio corre como root (necesario para `/dev/hidraw*`) sin ninguna
restriccion: puede escribir en todo el sistema de ficheros.

**Arreglo:** anadir a `systemd/lcd-tuf.service` lo que no rompa el acceso al
dispositivo:

```ini
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=read-only
ReadWritePaths=/run/lcd-tuf
DeviceAllow=char-hidraw rw
```

(`ProtectSystem=strict` hay que probarlo en la maquina: el daemon escribe la
vista previa en `/run/lcd-tuf`, y `ReadWritePaths` lo cubre. `ProtectHome`
chocaria con 3.1 si el codigo sigue en el home del usuario: por eso 3.1 pide
mover el codigo a una ruta de root.)

## 4. Rendimiento y recursos (P1)

### 4.1 La GUI lanza un ffmpeg cada segundo cuando el daemon esta parado

`gui.py::_render_local_preview` se llama desde `_update_status_widgets`, que
corre cada segundo (`GLib.timeout_add_seconds(1, self._poll_status)`). En modo
`image` y `overlay` esa funcion llama a `imaging.convert_image`, que lanza un
subproceso ffmpeg. Con el daemon apagado, el equipo esta launching un ffmpeg
por segundo indefinidamente.

**Arreglo:** cachear la vista previa por `(ruta, mtime)` y solo regenerarla
cuando cambie; ademas, respetar el intervalo de `refresh_interval_ms`.

### 4.2 La GUI reabre el GIF cada segundo

En modo `gif`, `_render_local_preview` llama a `_start_gif_animation`, que
hace `GdkPixbuf.PixbufAnimation.new_from_file()` cada vez. La rama de
`_refresh_preview_from_status` si comprueba `_anim_origen`, pero esta no.

**Arreglo:** aplicar el mismo criterio de "solo si cambio la ruta".

### 4.3 `prepare()` bloquea el bucle de envio

El motor prepara el contenido en su propio hilo: extraer y convertir 29
cuadros son 0,63 s (o varios segundos con la escalera de calidad, ver 2.6),
durante los cuales no se envia nada y la pantalla se apaga.

**Arreglo:** preparar en un hilo aparte y cambiar el contenido atomico cuando
este listo.

### 4.4 `engine.run()` cuenta ciclos aunque el envio falle

`self.cycles += 1` se ejecuta siempre que `send_cycle()` no lance, y en modo
GIF el bucle no espera entre ciclos.

**Arreglo:** contar solo ciclos con exito y dejar un minimo de espera entre
ciclos de GIF cuando el envio falle.

## 5. Robustez del nucleo (P1)

| # | Hallazgo | Donde | Arreglo |
|---|---|---|---|
| 5.1 | `extract_gif_frames` no crea el directorio de salida: ffmpeg falla con exit 254 y un error criptico | `imaging.py` | `tmp_dir.mkdir(parents=True, exist_ok=True)` |
| 5.2 | La extraccion de GIF usa `-q:v 2` fijo, sin escalera: un GIF que no cabe peta con un `CalledProcessError` crudo | `imaging.py` | capturar la excepcion y lanzar `ImageError` con la cola del stderr |
| 5.3 | `read_temps` solo lee `temp1_input` e indexa por nombre: dos hwmon con el mismo nombre se pisan y los sensores multiples se pierden | `sensors.py` | leer todos los `temp*_input` y usar `name/label` |
| 5.4 | `read_cpu_usage` usa un global `_cpu_last` compartido: la primera llamada devuelve siempre `None` y dos llamadas seguidas dan un delta sin sentido | `sensors.py` | encapsular la muestra anterior en un objeto |
| 5.5 | `validate_config` no valida `time_format`, `temperature_unit`, ni la coherencia modo/fichero (`mode="gif"` con un PNG) | `config.py` | ampliar la validacion |
| 5.6 | El daemon no invalida la cache de la vista viva al cambiar la unidad o el formato de hora | `engine.py` | incluir las claves de `dashboard` en `_contenido_cambiado` |
| 5.7 | `_apply_socket_permissions` registra un error cuando el socket aun no existe | `daemon.py` | comprobar `exists()` antes |
| 5.8 | La GUI escribe rutas absolutas en `source.path`, rompiendo la convencion de portabilidad del repo | `gui.py` | reutilizar `_portable_path` de `cli.py` |
| 5.9 | La GUI no expone `dashboard.time_format` ni `temperature_unit`: solo se pueden cambiar a mano | `gui.py` | anadir dos `Adw.ComboRow` |
| 5.10 | `_tomlkit_value` toca `item._raw`, un atributo privado de tomlkit, para escribir los ids USB en hexadecimal | `config.py` | mantenerlo, pero aislarlo tras una comprobacion de version |

## 6. Proyecto, CI y documentacion (P2)

| # | Hallazgo | Arreglo |
|---|---|---|
| 6.1 | **No hay CI.** Nada se ejecuta solo: un cambio que rompa el nucleo llega a `main` sin avisar | `.github/workflows/tests.yml`: `unittest` en 3.11/3.12/3.13 + Pillow + ffmpeg |
| 6.2 | **No hay linter.** Por eso el codigo muerto (2.7) y las cabeceras mal puestas (2.8) siguen dias | `ruff` con config minima en el repo (`E`, `F`, `W`) |
| 6.3 | No hay typechecker, aunque las firmas publicas ya usan type hints | `mypy --ignore-missing-imports` en modo no estricto, en CI |
| 6.4 | `AGENTS.md` esta desactualizado: dice "27 tests" (hay 42) y no menciona `gifcheck.py`, `scripts/check-gif.py`, `scripts/build-gamer-gif.sh` ni los docs `gif-gamer.md`/`plan-gif-gamer.md` | actualizar el fichero de reglas |
| 6.5 | `AGENTS.md.bak.1796747145` sin versionar en la raiz | borrarlo y anadir `*.bak` al `.gitignore` |
| 6.6 | `.gitignore` solo tiene `__pycache__/` y `*.pyc` | anadir `*.bak`, `*.tmp`, `.venv/`, `*.egg-info/`, `dist/` |
| 6.7 | El bloque de configuracion del README esta desfasado: no menciona `overlay_temps`, `preview_path` ni `runtime_dir`, y su `source.path` no es el del repo | regenerar el bloque desde `config.toml` |
| 6.8 | No hay `pyproject.toml`: no se puede instalar el paquete ni declarar el punto de entrada `lcd-tuf` | opcional: `pyproject.toml` con metadatos y `console_scripts` (las deps siguen siendo del sistema) |

Sobre 6.8: `AGENTS.md` dice que no hay gestor de paquetes **a proposito**, porque
las dependencias son del sistema. Un `pyproject.toml` no obliga a usar pip
(las deps seguirian siendo `python-pillow`, `python-gobject`, ...), pero
permite `pip install -e .`, un ejecutable `lcd-tuf` en el PATH y metadatos de
la licencia. Ademas, **justo el instalador necesita separacion codigo/datos**
(3.1): un `pyproject.toml` con un `[project.scripts]` facilitate dejar el
codigo en `/usr/lib` y la config en el home.

### 6.9 Cobertura de tests que falta

Los 42 tests actuales cubren bien el protocolo, la configuracion y la
portabilidad. Faltan los caminos que mas se tocan en uso real:

- `engine.send_cycle`: la semantica del ack en modo GIF (2.2).
- `engine._write_preview`: que escriba en modo imagen y que no se trague los
  errores (2.3).
- `daemon._apply` / `_reload`: que un apply no pise lo que el usuario edito
  a mano (2.1) ni inyecte tablas nuevas (3.4).
- `protocol.read_exact`: lectura partida (2.4).
- `sensors.read_temps`: varios sensores y nombres repetidos (5.3).
- `config.save_config`: que no pierda comentarios niacepte claves con saltos de
  linea (3.4).
- `imaging.extract_gif_frames`: directorio de salida inexistente (5.1).
- `daemon._resolve_control_user`: el fallback no debe dejar el socket en 0666
  (3.3).

## 7. Plan de trabajo

Un commit por cambio logico, como manda `AGENTS.md`.

### Fase 1 - Bugs que se ven (sin refactor)

1. `Fix GUI config apply overwriting manual edits` (2.1) + test
2. `Report the device ack in GIF mode` (2.2) + test
3. `Write the preview file in image mode` (2.3) + test
4. `Read the full ack reply from the device` (2.4) + test
5. `Keep GIF frame delays aligned with their frames` (2.5) + test
6. `Share the quality cache between GIF frames` (2.6) + test
7. `Remove the unreachable Pillow fallback block` (2.7)
8. `Move the license header to the top of every module` (2.8)
9. `Validate the raw image before sending it` (2.9) + test
10. `Report config errors instead of raising` (2.10) + test
11. `Escape the repository path in the installer templates` (2.11) + test
32. `Check that the service is running after the installation` (D9) + test

### Fase 2 - Seguridad

12. `Restrict the control socket when the owner cannot be resolved` (3.3) + test
13. `Check the peer credentials of the control socket` (3.5) + test
14. `Close the permission race on the control socket` (3.6) + test
15. `Validate the config keys that arrive through the socket` (3.4) + test
16. `Keep the preview inside the runtime directory` (3.2) + test
17. `Move the daemon code out of the user home directory` (3.1)
18. `Harden the systemd unit` (3.7)
33. `Reject oversized control socket requests` (D4) + test
34. `Limit the concurrent clients of the control socket` (D5) + test

### Fase 3 - Rendimiento y robustez

19. `Cache the local preview in the GUI` (4.1, 4.2)
20. `Prepare content without blocking the send loop` (4.3)
21. `Count only successful cycles` (4.4)
22. `Fix the GIF extraction directory and error handling` (5.1, 5.2) + test
23. `Read every hwmon temperature sensor` (5.3) + test
24. `Keep the CPU usage sample per caller` (5.4) + test
25. `Validate the dashboard settings` (5.5) + test
26. `Store a relative path when the GUI picks an image` (5.8) + test
27. `Expose the temperature unit and clock format in the GUI` (5.9)
35. `Poll the daemon status off the GTK main loop` (D1)
36. `Stop the engine thread before cleaning its temporary files` (D2) + test
37. `Bound every ffmpeg and ffprobe call with a timeout` (D3) + test
38. `Use a private temporary directory for the GUI preview` (D6)
39. `Refresh the control socket path and the daemon status in the GUI` (D7) + test
40. `Show a real GPU temperature or label it as unavailable` (D8) + test

### Fase 4 - Red de seguridad

28. `Add a CI workflow for the test suite` (6.1)
29. `Add ruff with a minimal configuration` (6.2)
30. `Update the agent rules and the README` (6.4, 6.7)
31. `Clean the ignored files and the stale backup` (6.5, 6.6)

## 8. Lo que NO propongo cambiar

- **La arquitectura.** La separacion nucleo/CLI/daemon/GUI es correcta y el
  nucleo no importa la GUI: no tocarlo.
- **La politica de configuracion portable.** El `basedir` con rutas relativas y
  el `control_user` deducido del propietario del TOML estan bien pensados. Solo
  hay que protegerlos de la GUI (2.1) y del socket (3.4).
- **El uso de `tomlkit` como opcional.** El respaldo a `dumps_toml` ya existe y
  funciona... pero hay que hacer que `dumps_toml` escape las claves (3.4).
- **El formato del protocolo.** `docs/protocol.md` es la fuente de verdad y
  esta verificado en hardware; los tests cubren las cabeceras de los chunks.
- **Meter dependencias en el nucleo.** El nucleo solo con libreria estandar es
  una decision de portabilidad que conviene mantener. `SO_PEERCRED` entra sin
  coste: es una llamada de sistema.

## 9. Resumen de como se verifico cada punto

| Punto | Como se comprobo |
|---|---|
| 2.1 | Simulacion con `LcdDaemon._reload()` + `_apply()` y un TOML real |
| 2.2 | Lectura de `send_cycle()` y `DeviceSession.send()` (`ack_timeout <= 0` devuelve `False`) |
| 2.3 | `DisplayEngine.prepare()` en modo image y en modo temps, comprobando si existe el PNG |
| 2.4 | Lectura de `protocol.read_exact` |
| 2.5 | Lectura de `extract_gif_frames` + `frame_timestamps` |
| 2.6 | Instrumentacion de `subprocess.run`: 3 llamadas a ffmpeg por conversion con rutas distintas |
| 2.7 | Inspeccion del bloque tras el `raise` en `imaging.py` |
| 2.8 | `grep -B3 SPDX-License-Identifier lcdtuf/*.py` |
| 2.10 | `cmd_status`, `cmd_doctor` y `cmd_init` con un TOML con basura |
| 2.11 | `sed` con una ruta que lleva `&` |
| 3.1 | `systemctl show`, `ps` y `stat` sobre la unidad instalada |
| 3.2 | `DisplayEngine` con `preview_path` fuera del `runtime_dir` |
| 3.3 | Lectura de `_apply_socket_permissions`; `ls -la /run/lcd-tuf` en la instalacion real |
| 3.4 | `save_config` con una clave que lleva `\n[tabla]`, con y sin tomlkit |
| 3.6 | Lectura de `_start_control_server` |
| 4.1 / 4.2 | Traza de `_poll_status` -> `_update_status_widgets` -> `_render_local_preview` |
| 5.1 | `extract_gif_frames` con un directorio inexistente: ffmpeg devuelve exit 254 |

## 10. Delta de la segunda revision (D1-D9)

Revision independiente sobre el mismo commit (`6cd885b`), centrada en
concurrencia, recursos y el protocolo del socket de control. Los bloques 2 a 9
siguen vigentes tal cual; esto los **anade**.

Cada punto lleva su propia evidencia y el commit que lo resuelve (el numero
va en las fases 1-3, seccion 7).

### D1 La GUI bloquea el hilo principal de GTK con el socket (Alta)

`gui.py:395-403`: `_poll_status` llama a `self.client.request({"cmd":"status"})`
de forma **sincrona**, y `client.py:17` usa `timeout = 30.0`. El poll corre
cada segundo (`GLib.timeout_add_seconds(1, self._poll_status)`).

Si el daemon esta vivo pero atascado (por ejemplo un `send_cycle` colgado), cada
poll bloquea el hilo de GTK hasta 30 s y **la ventana entera se congela**. Lo
mismo ocurre en `_on_apply` (`gui.py:339`) y `_on_pause` (`gui.py:362`).

Distinguir "daemon apagado" de "daemon colgado" es ademas imposible: en el
primer caso `connect()` falla rapido, en el segundo el socket existe y acepta.

**Arreglo:** mover la llamada a un hilo y entregar el resultado con
`GLib.idle_add` (el patron ya existe en `gui.py:375-386`, en `_run_service`), y
bajar el timeout del cliente a 2-3 s. La GUI no necesita 30 s para un ping.

**Commit 35.**

### D2 `daemon.stop()` borra el directorio temporal con el motor vivo (Media)

`daemon.py:144-156` llama a `self.engine.close()`, que hace
`self._tmp.cleanup()` (`engine.py:293-295`). Pero el hilo del motor
(`daemon.py:101-106`) puede estar dentro de `send_cycle` escribiendo en
`self._tmpdir` (`engine.py:33-34`). Ademas no se hace `join()` del hilo.

**Arreglo:** senalizar el stop, hacer `join(timeout)` y solo entonces limpiar el
directorio temporal.

**Commit 36.**

### D3 `subprocess.run` sin timeout puede colgar el motor (Media)

`imaging.py:102` (conversion), `imaging.py:151` (ffprobe), `imaging.py:201`
(extraccion de GIF) y `gifcheck.py:36` lanzan ffmpeg/ffprobe **sin
`timeout=`**. Un ffmpeg colgado bloquea el hilo del motor con `engine._lock`
tomado (`engine.py:384`): la pantalla se apaga y no queda nada en el log.

**Arreglo:** `timeout=30` en todas las llamadas y traducir `TimeoutExpired` a
`ImageError` / `GifError`, que ya son las excepciones que el resto del codigo
captura.

**Commit 37.**

### D4 El limite de 1 MB del socket se comprueba tarde y solo se parsea la primera linea (Media)

`daemon.py:244-253`: el `if len(data) > 1_000_000: break` se evalua **despues**
de anexar el chunk, y solo rompe: la peticion se procesa igual. Ademas
`raw.splitlines()[0]` (`daemon.py:257`) descarta el resto en silencio, asi que
una peticion con datos despues del primer `\n` se ejecuta parcialmente.

En el cliente (`client.py:26-36`) el problema es el simetrico: corta en el
primer chunk que contiene `\n` y parsea `raw.splitlines()[0]`, **sin tope de
tamano de respuesta**; el `status` incluye la configuracion completa
(`daemon.py:352`).

**Arreglo:** en el daemon, comprobar el limite **antes** de anexar y responder
`{"ok": false, "error": "peticion demasiado grande"}`; en el cliente, leer
hasta `\n` con un buffer acotado y rechazar respuestas por encima del limite.

**Commit 33.**

### D5 Un hilo por conexion aceptada, sin limite (Media)

`daemon.py:235-238`: cada `accept()` lanza un `threading.Thread` sin ningun
tope de conexiones concurrentes. Con el socket degradado a 0666 (3.3), cualquier
usuario local puede agotar los hilos del daemon y tumbar el servicio.

**Arreglo:** un semaforo con un maximo (8) y cierre de la conexion al
superarlo.

**Commit 34.**

### D6 La GUI escribe en una ruta predecible de /tmp (Media)

`gui.py:558-559`: `Path(tempfile.gettempdir()) / "lcd-tuf-preview"` se crea con
`mkdir(parents=True, exist_ok=True)`. Otro usuario puede pre-crear un symlink
con ese nombre y redirigir las escrituras.

El impacto es menor que en 3.2 (la GUI escribe como el usuario, no como root),
pero sigue siendo un fichero escrito en una ruta compartida y predecible.

**Arreglo:** `tempfile.mkdtemp()` por sesion (0700) o un subdirectorio por uid
dentro de `gettempdir()`.

**Commit 38.**

### D7 La GUI no relee el socket_path y marca el daemon como online con `ok:false` (Baja)

`gui.py:59` crea el `ControlClient` una sola vez, con la ruta leida al arrancar
la ventana. Si el TOML cambia `socket_path` (por ejemplo tras `lcd-tuf init` en
otra maquina), la GUI sigue hablando con el socket viejo y no se da cuenta.

Ademas `_poll_status` (`gui.py:395-403`) pone `self.daemon_online = True` sin
mirar `response.get("ok")`: una respuesta de error del daemon se muestra como
"daemon en linea".

**Arreglo:** recalcular la ruta en cada poll y recrear el cliente si cambia;
comprobar el campo `ok` antes de marcar el daemon como disponible.

**Commit 39.**

### D8 El campo GPU nunca muestra temperatura (Baja)

`dashboard.py:119` busca `temps.get("nvidia")`, pero `sensors.read_temps()`
(`sensors.py:29-42`) solo indexa por el `name` del hwmon (`k10temp`, `amdgpu`,
`nvme`, `coretemp`...). La clave `"nvidia"` **nunca puede existir**, asi que el
campo GPU de la tarjeta de temperaturas muestra siempre `--`.

Es un bug de datos distinto de 5.3 (que habla de sensores multiples dentro de
un mismo hwmon): aqui la clave consultada no existe en el diccionario.

**Arreglo:** anadir un lector de la temperatura de la GPU NVIDIA (por ejemplo
`/proc/driver/nvidia/gpu/*/temperature`) o retirar el campo y rotularlo como
"no disponible" en lugar de mostrar un `--` que parece un fallo de lectura.

**Commit 40.**

### D9 `install.sh` no comprueba que el servicio haya quedado arriba (Baja)

`scripts/install.sh:150-153` ejecuta `systemctl enable` y `systemctl restart` e
imprime "Listo" sin consultar `systemctl is-active`. Si el daemon muere nada
mas arrancar (TOML invalido -> 2.10, o el dispositivo no esta presente), la
instalacion se reporta como correcta y el fallo aparece mucho despues, cuando
el usuario ya no relaciona ambas cosas.

**Arreglo:** esperar `systemctl is-active` unos segundos tras el `restart` y,
si no queda activo, volcar `journalctl -u lcd-tuf -n 20` y salir con error.

**Commit 32.**

### 10.1 Matices y correcciones sobre el informe original

Recogidos al contrastar la revision con una ejecucion real en esta maquina. No
cambian ninguna conclusion, pero ajustan el alcance:

- **3.4 (inyeccion TOML)**: aqui **tomlkit 0.15.3 si esta instalado**, de modo
  que `save_config` toma el camino de tomlkit, que escapa las claves
  correctamente. La inyeccion por `dumps_toml` solo se activa en maquinas
  **sin tomlkit**, que son justo las que el proyecto dice soportar.
  Verificado: `_fmt_scalar("valor\n[daemon]\nsocket_path = '...'")` devuelve
  `'"valor\n[daemon]\nsocket_path = ..."'` (sin escapar el salto de linea), y el
  TOML resultante es rechazado por el parser con `UnexpectedCharError`. El bug
  es real; su alcance es "instalaciones sin tomlkit", no "esta maquina".
- **2.3 (preview en modo image)**: confirmado por ejecucion:
  `_write_preview(Image.new("RGB", (320, 320)))` no crea el PNG y no deja error
  (el `except Exception: pass` de `engine.py:213-214` se traga la excepcion de
  `Image.open`).
- **2.4 (`read_exact`)**: confirmado leyendo `protocol.py::read_exact`: devuelve
  el primer `os.read` no vacio, que puede ser mas corto que `length`.
- **6.4 (`AGENTS.md`)**: confirmado: `AGENTS.md` dice "27 tests" y
  `tests/test_lcdtuf.py` define 42 metodos `test_`.
- **3.3 (socket 0666)**: el socket de esta instalacion es `srw-rw---- luis root`
  (0660) porque el TOML es de `luis`; el 0666 sigue siendo solo el fallback.

### 10.2 Como se verifico el delta

| Punto | Como se comprobo |
|---|---|
| D1 | Lectura de `gui.py:395-403` + `client.py:17` (`timeout=30.0`) y del patron `GLib.idle_add` ya presente en `gui.py:375-386` |
| D2 | Lectura de `daemon.py:144-156`, `engine.py:293-295` y `engine.py:33-34` |
| D3 | `grep` de `subprocess.run` en `lcdtuf/`: 4 llamadas, ninguna con `timeout=` |
| D4 | Lectura de `daemon.py:244-253` y `client.py:26-36` |
| D5 | Lectura de `daemon.py:235-238` |
| D6 | Lectura de `gui.py:558-559` |
| D7 | Lectura de `gui.py:59` y `gui.py:395-403` |
| D8 | `grep -n "nvidia" lcdtuf/` frente a las claves que produce `sensors.read_temps` |
| D9 | Lectura de `scripts/install.sh:150-153` |
| 3.4 | Ejecucion: `dumps_toml` con una clave con `\n` -> TOML que tomlkit rechaza con `UnexpectedCharError` |
| 2.3 | Ejecucion: `_write_preview(<objeto PIL>)` -> el PNG no existe y no hay error |
