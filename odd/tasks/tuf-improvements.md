# Mejoras de lcd-tuf: bugs, seguridad, rendimiento y red de seguridad

Documento de feature (ODD). Especificacion: `docs/plan-mejoras.md` (revision
verificada por ejecucion sobre el commit `6cd885b`, con un delta de segunda
revision en su seccion 10). Implementar aqui significa cerrar cada punto de
ese informe, en el orden de sus fases, con test primero.

## Specs

Las cadenas entre comillas son literales: taken del pedido del usuario y del
informe `docs/plan-mejoras.md`. Cada `S#` es un criterio comprobable.

**S1 (raiz de ejecucion root)** - "El daemon corre como root y hace import lcdtuf desde PYTHONPATH=/home/luis/Documentos/lcd-tuf, un directorio propiedad de luis." El servicio no debe ejecutar codigo propiedad de un usuario sin privilegios; el codigo vive en una ruta de root y el `config.toml` en el home del usuario.

**S2 (escritura arbitraria como root)** - "preview escrito en: <tmp>/destino/sub/atribuido.png", "permisos: 0o644 uid: 0 (root)", "dirs creados fuera del runtime_dir: ['destino/sub', 'destino/sub/atribuido.png']". El daemon no debe crear directorios ni escribir ficheros fuera de su `runtime_dir` por indicacion del TOML.

**S3 (socket escribible por cualquiera)** - "daemon.py:226 cae a 0666 - escribible por cualquier usuario local - cuando no puede deducir el control_user". El socket de control nunca debe quedar con permisos de escritura para el grupo `other`.

**S4 (inyeccion de tablas TOML)** - "-> TOML CORRUPTO: Cannot declare ('daemon',) twice". Una clave con salto de linea no puede inyectar cabeceras de tabla en el TOML escrito, ni con tomlkit ni con el respaldo `dumps_toml`.

**S5 (vista previa rota en modo image)** - "MODO IMAGE -> existe: False <- deberia ser True" y "content_error: None <- el error desaparece". En modo `image` el fichero de vista previa debe escribirse, y un error al prepararlo debe quedar registrado en `content_error`, no tragado.

**S6 (carrera de permisos del socket)** - "carrera entre bind() y chmod()". Entre `bind()` y el ajuste de permisos el socket no debe ser conectable por terceros.

**S7 (secuestro de instancia)** - Antes de borrar un socket existente, el daemon debe comprobar si responde; si responde, no debe arrancar. Al parar, solo debe borrar el socket que el mismo proceso enlazo.

**S8 (socket sin autenticacion de par)** - "no hay autenticacion: nada de token ni SO_PEERCRED". El daemon debe comprobar las credenciales del par (`SO_PEERCRED`) contra el usuario de control.

**S9 (configuracion corrupta sin capturar)** - "la CLI revienta con excepcion sin capturar (cmd_status, cmd_doctor, cmd_init -> ValueError) y la GUI no abre". Un TOML invalido debe producir un mensaje claro, no un traceback, en la CLI y en la GUI.

**S10 (perdida de ediciones manuales)** - "apply ok: True / daemon tras apply -> celsius <- edicion perdida". La GUI debe enviar solo las claves que el usuario cambio, nunca la configuracion completa.

**S11 (lectura partida del ack)** - "read_exact no lee exactamente N bytes". La confirmacion del dispositivo debe leerse completa o fallar por timeout, nunca por una lectura parcial.

**S12 (install sin verificar)** - "install.sh no escapa la ruta (& en la ruta genera ExecStart=...dir__REPO__con__REPO__amp/..., verificado)" y la instalacion debe comprobar que el servicio queda activo.

**S13 (unidad sin endurecer)** - "la unidad systemd sin ProtectSystem/NoNewPrivileges". La unidad debe declarar las restricciones que no rompan el acceso a `/dev/hidraw*`.

**S14 (GUI congelada por trabajo bloqueante)** - "La GUI performs blocking network + CPU work on the GTK main loop". El poll de estado no puede bloquear el hilo principal de GTK mas alla del timeout del cliente.

**S15 (ffmpeg sin timeout)** - Ninguna llamada a ffmpeg o ffprobe puede quedar bloqueada indefinidamente; el motor no puede quedarse con el lock tomado sin dejar rastro.

**S16 (framing del socket)** - Una peticion mayor de 1 MB debe rechazarse con error explicito; el cliente debe leer una sola respuesta completa y acotada.

**S17 (datos muertos en el panel)** - El campo de temperatura de GPU no debe depender de una clave que `read_temps()` no puede producir ("nvidia").

**S18 (cobertura automatica)** - "no hay CI ni linter, asi que nada de esto se detecta solo". El repositorio debe ejecutar la suite de tests de forma automatica.

**S19 (reglas del repo desactualizadas)** - "`AGENTS.md` esta desactualizado: dice '27 tests' (hay 42)".

**S20 (clientes concurrentes sin tope)** - El socket de control acepta una conexion por hilo y sin limite: con el socket degradado (S3) cualquier proceso local puede agotar los hilos del daemon. El numero de clientes concurrentes tiene que estar acotado.

**S21 (parada ordenada del motor)** - Al parar, el daemon borra el directorio temporal del motor mientras el hilo del motor puede seguir escribiendo en el. Hay que senalizar el stop, esperar al hilo y solo entonces limpiar.

## Tasks

Una linea por commit. `F1`-`F4` son las fases del plan; `T#` el commit.
Ruta: `inline` (el padre lo hace) o `worker` (subagente con superficie de
edicion acotada). Ningun commit sale de la rama de trabajo sin pasar `R1`.

| ID | Spec | Ruta | Commit |
|---|---|---|---|
| T1 | S10 | inline | `Fix GUI config apply overwriting manual edits` |
| T2 | S11 | inline | `Report the device ack in GIF mode` |
| T3 | S5 | inline | `Write the preview file in image mode` |
| T4 | S11 | inline | `Read the full ack reply from the device` |
| T5 | S5 | inline | `Keep GIF frame delays aligned with their frames` |
| T6 | S5 | inline | `Share the quality cache between GIF frames` |
| T7 | S19 | inline | `Remove the unreachable Pillow fallback block` |
| T8 | S19 | inline | `Move the license header to the top of every module` |
| T9 | S5 | inline | `Validate the raw image before sending it` |
| T10 | S9 | inline | `Report config errors instead of raising` |
| T11 | S12 | inline | `Escape the repository path in the installer templates` |
| T12 | S12 | inline | `Check that the service is running after the installation` |
| T13 | S3 | inline | `Restrict the control socket when the owner cannot be resolved` |
| T14 | S8 | inline | `Check the peer credentials of the control socket` |
| T15 | S6 | inline | `Close the permission race on the control socket` |
| T16 | S4 | inline | `Validate the config keys that arrive through the socket` |
| T17 | S2 | inline | `Keep the preview inside the runtime directory` |
| T18 | S1 | inline | `Move the daemon code out of the user home directory` |
| T19 | S13 | inline | `Harden the systemd unit` |
| T20 | S16 | inline | `Reject oversized control socket requests` |
| T21 | S20 | inline | `Limit the concurrent clients of the control socket` |
| T42 | S7 | inline | `Refuse to start when another daemon owns the socket` |
| T22 | S5 | inline | `Cache the local preview in the GUI` |
| T23 | S5 | worker | `Prepare content without blocking the send loop` |
| T24 | S11 | inline | `Count only successful cycles` |
| T25 | S15 | inline | `Fix the GIF extraction directory and error handling` |
| T26 | S17 | inline | `Read every hwmon temperature sensor` |
| T27 | S17 | inline | `Keep the CPU usage sample per caller` |
| T28 | S9 | inline | `Validate the dashboard settings` |
| T29 | S10 | inline | `Store a relative path when the GUI picks an image` |
| T30 | S17 | inline | `Expose the temperature unit and clock format in the GUI` |
| T31 | S14 | worker | `Poll the daemon status off the GTK main loop` |
| T32 | S21 | inline | `Stop the engine thread before cleaning its temporary files` |
| T33 | S15 | inline | `Bound every ffmpeg and ffprobe call with a timeout` |
| T34 | S14 | inline | `Use a private temporary directory for the GUI preview` |
| T35 | S7 | inline | `Refresh the control socket path and the daemon status in the GUI` |
| T36 | S17 | inline | `Show a real GPU temperature or label it as unavailable` |
| T37 | S18 | inline | `Add a CI workflow for the test suite` |
| T38 | S18 | inline | `Add ruff with a minimal configuration` |
| T39 | S19 | inline | `Update the agent rules and the README` |
| T40 | S19 | inline | `Clean the ignored files and the stale backup` |

Fases: F1 = T1-T12 (bugs visibles), F2 = T13-T21 (seguridad), F3 = T22-T36
(rendimiento y robustez), F4 = T37-T40 (red de seguridad). T7 y T8 no llevan
test porque no cambian comportamiento observable.

T42 se anadio a F2: el secuestro de instancia del socket es un hallazgo de
seguridad de la misma familia que S6, y se cierra en el mismo commit.

## Log

**L1** (pedido original, literal): "hola" ... "explora y propon mejoras"

**L2** (revision del usuario, literal): "esto es lo mismo que encontraste? Lo mas grave: el servicio root ejecuta codigo de un directorio tuyo" seguido del informe con los bloques 3.1 a 3.7, 2.1 a 2.11, 4.1 a 4.4, 5.1 a 5.10 y 6.1 a 6.9. El usuario confirmo que el informe de `docs/plan-mejoras.md` es la base valida ("Actualice el informe completo: 11 bugs, 7 hallazgos de seguridad, 10 de robustez, 8 de proceso, plan en 4 fases (31 commits) y la tabla de como se verifico cada punto").

**L3** (decisiones del usuario):
- "Primero fusionar los dos planes" -> bajar `docs/plan-mejoras.md` a git y anexar el delta de la segunda revision (seccion 10, D1-D9) con sus matices, sin tocar codigo todavia.
- Decision de la sesion anterior citada en L2: "Si quieres, empiezo por Fase 2 (seguridad)".

**L4** (evidencia de esta sesion):
- Confirmado por ejecucion: `_write_preview(<objeto PIL>)` no crea el PNG y no deja error (S5).
- Confirmado por ejecucion: `dumps_toml` escribe el salto de linea sin escapar y el TOML resultante lo rechaza el parser (S4).
- Confirmado por ejecucion: `tomlkit 0.15.3` SI esta instalado en esta maquina, asi que el camino real de `save_config` es tomlkit; la inyeccion solo se activa sin tomlkit. Alcance corregido en la seccion 10.1.
- Confirmado por lectura de la unidad instalada: `PYTHONPATH=/home/luis/Documentos/lcd-tuf`, sin `User=`, con `Restart=always` (S1).
- Confirmado por lectura: `grep -c "def test_"` = 42 metodos de test; `AGENTS.md` dice 27 (S19).
- Delta propio de esta sesion (D1-D9, seccion 10 del plan) anadido al informe original.

**L5** (proceso): la revision original de esta sesion no busco `docs/plan-mejoras.md` y propuso un informe paralelo. El archivo existia sin versionar desde el 11-dic. Para que no se pierda otra vez: versionarlo en el primer commit de este documento.

**L6** (frontera de commit y base de rama):
- Commit que versiona el plan y este documento: `9c1d590` ("Add the improvement plan and merge the second review"), rama `chore/plan-mejoras`.
- La rama parte de `feat/gif-gamer` (6cd885b), **no de `main`**: `main` esta 8 commits atras y el informe se hizo sobre el estado de `feat/gif-gamer`. Publicar esta rama implica publicar tambien esos 8 commits.
- El commit es solo documentacion (875 lineas anadidas: 753 del informe que estaba sin versionar y 122 de este documento). No hay codigo ni tests en el.
- `AGENTS.md.bak.1796747145` sigue sin versionar a proposito: su limpieza es T40 (fase F4).

**L7** (Fase 2 en curso, rama `chore/plan-mejoras`):
- `f2e9dbb` T13 (S3): el socket nunca cae a 0666; el fallback es 0600 con aviso en el journal, y el grupo del socket es el del usuario de control.
- `624c044` T15 + T42 (S6, S7): el socket nace con umask 0177 (0600), un segundo daemon se niega a arrancar si el socket responde, y al parar solo se borra el socket que este proceso enlazo (comparando inodo).
- `195f5ef` T14 (S8): credenciales de par con `SO_PEERCRED`; solo root o el usuario de control.
- `6949556` T16 (S4): lista blanca de secciones y claves para lo que llega por el socket, y el escritor TOML sin tomlkit escapa claves y valores (una clave con salto de linea ya no inyecta tablas).
- `3cab291` T17 (S2): la vista previa se resuelve dentro del `runtime_dir`; fuera de ahi, se usa la de por defecto.
- `e698884` T20 + T21 (S16, S20): el limite de 1 MB se comprueba antes de anexar, una peticion con datos de mas se rechaza, el cliente topa la respuesta y hay un tope de clientes concurrentes.
- `64a7bb1` (S2 ampliado): el `runtime_dir` solo se acepta bajo `/run` cuando el daemon corre como root, el socket de control vive dentro del runtime_dir, y esas tres rutas ya no se pueden cambiar desde el socket (`daemon.runtime_dir`, `daemon.socket_path`, `daemon.preview_path` son de despliegue).
- T18 y T19 (codigo fuera del home y unidad endurecida) se estan implementando en un worker con superficie acotada: `scripts/install.sh`, `systemd/lcd-tuf.service`, `tests/test_lcdtuf.py`.

**L8** (F1 y F2 cerradas; F3 en curso):
- F1 completa: T1 (`a738a8b`, la GUI ya no pisa las ediciones a mano), T2+T3 (`d634d06`, el ack se pide en el primer cuadro y la vista previa se escribe en modo imagen), T4 (`500aa6b`, `read_exact` lee los bytes que pide), T5+T6 (`edb40de`, delays alineados y cache de calidad compartida), T7+T8 (`fc90658`, codigo muerto y cabeceras), T9+T10 (`624ef7a`, el modo raw valida el JPEG y un TOML invalido no revienta la CLI ni la GUI), T11 (cerrado de paso por `scripts/render-template.py`, que sustituye al `sed`), T12 (`cd15070`, el instalador comprueba que el servicio queda activo).
- F2 completa: T13 (`f2e9dbb`), T15+T42 (`624c044`), T14 (`195f5ef`), T16 (`6949556`), T17 (`3cab291`), T20+T21 (`e698884`), T18 (`56fb352`), T19 (`d6f86a5`), T43 (`bcde7f5`, el desinstalador borra el codigo de root). Ademas `64a7bb1`: el runtime_dir solo bajo /run si el daemon corre como root, el socket dentro del runtime_dir y esas tres rutas ya no se cambian desde el socket.
- Tests: 79 en `tests/test_lcdtuf.py` (42 al empezar).
- Revision nativa: el assessor la marco de riesgo **alto** con `reviewDue` (escalado por item 2, seguridad). El ciclo se creo (`review-5111f4cf99499bed`) y el grupo de 4 revisores (risk, resilience, readability, reliability) dio un pronostico de 4 model runs, pero la ejecucion se frenó por configuracion del host: **no hay modelo asignado para `review-risk`** en el routing global de Gentle Shell. La configuracion de esa carpeta esta protegida y no se puede tocar desde la sesion: la tiene que ajustar la persona.
- Verificador independiente (`gentle-ai-verify`) en marcha sobre el rango `6cd885b..HEAD`.
- F3 en curso: T24 (solo cuentan los ciclos enviados), T25 (directorio de salida y errores de ffmpeg), T26+T27 (todos los sensores y muestreador de CPU por consumidor), T33 (tope de tiempo en ffmpeg y ffprobe), T32 (el daemon espera al hilo del motor antes de limpiar), T36 (temperatura de la GPU NVIDIA), T31+T34+T35 con un worker (GUI).

**L9** (F3 y F4):
- F3 (en el arbol, se commitea al liberar el worker de la GUI): T23 el contenido se prepara fuera del lock del motor y se cambia de golpe, T24 solo cuentan los ciclos enviados, T25 el directorio de salida del GIF se crea y los errores de ffmpeg se traducen, T26+T27 se leen todos los sensores del hwmon (con etiqueta) y cada consumidor de la CPU usa su propio muestreador, T32 el daemon espera al hilo del motor antes de borrar su directorio temporal, T33 todas las llamadas a ffmpeg y ffprobe tienen tope de tiempo, T36 la temperatura de la GPU NVIDIA se lee de `/proc/driver/nvidia`.
- F4 completa: `fa72fb1` (CI con la suite en 3.12-3.14 y job de ruff, `ruff.toml`, `.gitignore` y `AGENTS.md` al día) y `2c19e2f` (el bloque de configuracion del README vuelve a ser el del repo y la seccion de instalacion cuenta el modelo de codigo/configuracion).
- `ruff` no se puede ejecutar en esta maquina (no hay `pip` ni el binario), asi que el job de lint de la CI no se ha podido verificar aqui: las reglas elegidas (E4, E5, E7, E9, F) se midieron con un analizador propio y el arbol no tiene imports sin usar ni lineas de mas de 95 caracteres, pero el primer run de la CI puede sacar algo.

**L10** (cierre de las cuatro fases):
- T22 y T31+T34+T35: `98b7e6f` (la GUI no bloquea el hilo de GTK, el directorio de la vista previa es privado, la ruta del socket se relee y se comprueba el `ok`; la vista previa local se cachea).
- T23+T24+T25+T26+T27+T32+T33+T36: `32ae06d` (el contenido se prepara fuera del lock, topes de tiempo en ffmpeg y ffprobe, directorio de salida del GIF, todos los sensores del hwmon, muestreador de CPU por consumidor, la GPU NVIDIA, y el daemon espera al hilo del motor).
- T28: `245acd5` (se validan el formato del reloj, la unidad de temperatura y la coherencia entre el modo y el fichero, solo cuando el fichero existe).
- T29+T30: `d291af2` (la GUI guarda la imagen con ruta relativa y expone el reloj y las unidades).
- T11 y T12: T12 en `cd15070`; T11 (escapar la ruta al sustituir los marcadores) llego con `scripts/render-template.py` en `56fb352`.
**L11** (verificacion independiente):
- El verificador (`gentle-ai-verify`) reviso el rango `6cd885b..cd15070` con pruebas reales (socket de verdad, daemon de verdad, como root simulado) y dio **S1, S2, S3, S6, S7, S8, S13, S16 y S20 cumplidas**, mas los puntos 2-5 del encargo.
- Defectos que encontro y que se han corregido en `c36ffde`:
  - **D1 (grave, introducido aqui)**: la plantilla de la unidad habia perdido la seccion `[Install] WantedBy=multi-user.target`, asi que el servicio no se habilitaba en el arranque y el instalador reportaba "Listo" igual. Corregido y con test.
  - **D2**: el instalador ejecutaba `scripts/render-template.py` (del checkout del usuario) como root. Ahora el renderizado se hace como el usuario del servicio y root solo copia el resultado.
  - **D3 (preexistente)**: una seccion que no es una tabla se aceptaba, reventaba el manejador y dejaba `daemon = "x"` en el TOML. Ahora se rechaza.
  - **D4 (preexistente)**: el escritor TOML sin tomlkit no escapaba los caracteres de control (`\x07`), y el parser los rechaza. Ahora se escapan.
  - **D5**: `daemon.control_user` se podia cambiar desde el socket, moviendo el ancla de las credenciales de par. Ahora es clave de despliegue.
  - **D7 (advisory)**: el daemon ajustaba los permisos del `runtime_dir` sin mirar de quien era. Ahora solo si es suyo.
- Queda sin corregir a proposito: **D6**, el `umask(0177)` del `bind()` es de todo el proceso durante unos microsegundos (no hay forma de acotarlo mas sin cambiar el modo de crear el socket).
- La revision nativa (RDD) sigue sin poder ejecutarse: el routing global de Gentle Shell no tiene modelo para las lentes de revision. Es lo unico que bloquea el cierre formal de la revision.

**L12** (instalacion real en la maquina):
- La primera instalacion falló con "Unit lcd-tuf.service has a bad unit file setting": la plantilla llevaba `WorkingDirectory="__LIBDIR__"` entrecomillado y **systemd no quita las comillas en `WorkingDirectory` ni en `Environment`** (solo en `ExecStart`). Corregido en `d33c274` y `cf96d6c`, con un test que pasa la unidad renderizada por `systemd-analyze verify` para que no vuelva a colarse.
- La segunda instalacion fue bien: servicio `active` y `enabled`, ejecutando el codigo de `/usr/lib/lcd-tuf`, con el socket en `srw-rw---- luis luis` (0660, nunca 0666) y el daemon respondiendo por el socket. En produccion se ve el arreglo del ack (`Ultimo ack: True` en modo GIF, antes siempre `False`) y el de los sensores (ya salen `k10temp/Tctl`, `amdgpu/edge`, `nvme/Composite`...).
- `343aca8`: `UMask=0077` (sin el, el preview.png quedaba en 0644 y cualquier usuario local podia ver lo del panel) y `ProtectClock`, `ProtectKernelLogs`, `ProtectKernelModules`, `ProtectControlGroups` y `SystemCallArchitectures=native`. `ProtectKernelTunables` queda fuera a proposito: el daemon re-ata el USB escribiendo en sysfs.
- El score de `systemd-analyze security` sigue siendo alto (8.2) por lo inevitable: el daemon corre como root para abrir `/dev/hidraw*` y no puede usar `PrivateDevices` ni `ProtectHome`.

**L13** (el daemon sin root):
- `docs/plan-sin-root.md` (escrito por un subagente, no por el padre).detailaba el plan; el padre lo implemento en `56743fb` y `1a947a1`.
- Lo que cambia: el servicio corre **como el usuario que instala**, con el grupo `lcd-tuf` como grupo suplementario (creado con `sysusers.d`, asi que el usuario no tiene que meterse en el grupo) y una regla udev `MODE="0660", GROUP="lcd-tuf", TAG+="uaccess"` para el dispositivo. La unidad lleva `User=__USER__` y `RuntimeDirectoryMode=0700`.
- Los tres motivos del root: (1) abrir el `hidraw` -> regla udev con grupo; (2) escribir el `config.toml` -> se resuelve solo al correr como el usuario; (3) re-atar el USB tras suspender -> helper de root puntual (`scripts/system-sleep-rebind.sh`, subcomando `lcdtuf rebind`), que **no** se instala por defecto porque falta medir si el kernel sigue desatando las interfaces.
- El modo root se conserva: `scripts/install.sh --root` deja la unidad sin `User=` (escape hatch).
- `lcdtuf/cli.py` gana el subcomando `rebind` y `doctor` informa del grupo del dispositivo; `daemon.py` avisa con un mensaje claro (sin traceback) cuando no puede crear su directorio de trabajo.
- 125 tests. La unidad renderizada pasa `systemd-analyze verify` en los dos modos.
- **Pendiente**: instalar en la maquina (pide sudo) y comprobar que el daemon abre el panel como usuario y que el panel sobrevive a una suspension.

- Queda pendiente fuera del codigo: (a) la revision nativa no pudo ejecutarse porque el routing global de Gentle Shell no tiene modelo para `review-risk` (lo tiene que asignar la persona en los ajustes); (b) el `uninstall.sh` y la unidad solo se han probado en `--dry-run` y con `bash -n`, no en una instalacion real, porque eso pide root y reiniciar el servicio en esta maquina; (c) el job de `ruff` de la CI es el primero que se ejecuta, asi que puede sacar avisos.
