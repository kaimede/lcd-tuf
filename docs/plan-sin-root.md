# Plan: ejecutar lcd-tuf sin root

Objetivo: que el proceso de larga duracion (daemon) y la GUI corran como el
usuario normal. Root queda reducido a la instalacion (copiar a `/usr/lib`,
regla udev y unidad systemd), que es un paso unico y explicito.

## Por que hoy hace falta root

No es una decision de diseno: son tres permisos concretos del sistema.

| Necesidad | Quien la exige | Se puede quitar |
|---|---|---|
| Abrir `/dev/hidrawN` (modo `0600 root:root` por defecto) | kernel/udev | Si: regla udev con grupo o `uaccess` |
| Escribir en `/sys/bus/usb/drivers/usbhid/bind` tras suspend/resume | `protocol.rebind_usbhid` | Si: sacarlo del daemon (helper de root puntual) o delegarlo a udev |
| Instalar codigo en `/usr/lib`, unidad y regla udev | `scripts/install.sh` | Si, con un modo `--user`; o dejarlo como instalacion de root |

El resto del daemon ya no necesita privilegios: escribe su vista previa y su
socket dentro de `/run/lcd-tuf`, y solo toca el `config.toml` del usuario
(comando `apply`), que como usuario es justo lo correcto.

La conclusion importante: **cero root en ejecucion es alcanzable; cero root
en la instalacion no**, porque crear una regla udev o un grupo es una accion
de administrador. El plan reduce root a ese momento.

## Diseno propuesto

### 1. Permisos del dispositivo: grupo dedicado, no `uaccess` a secas

Regla udev (`/etc/udev/rules.d/70-lcd-tuf.rules`):

```udev
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0b05", ATTRS{idProduct}=="1c7b", MODE="0660", GROUP="lcd-tuf", TAG+="uaccess"
```

- `GROUP="lcd-tuf"` funciona aunque no haya sesion iniciada (arranque, linger,
  SSH sin seat). `TAG+="uaccess"` se mantiene como extra para que la CLI y las
  pruebas manuales funcionen en la sesion grafica sin pertenecer al grupo.
- El grupo se crea con una entrada `sysusers.d` (paquete systemd, ya instalado):

```sysusers
g lcd-tuf - -
```

- El servicio no obliga a meter al usuario en el grupo: la unidad declara
  `SupplementaryGroups=lcd-tuf` y el kernel le da el grupo al proceso aunque
  la cuenta no lo tenga en `/etc/group`. Sin cerrar sesion ni tocar `usermod`.

Alternativa descartada: solo `TAG+="uaccess"`. Con un servicio de usuario y
`enable-linger`, el ACL de logind no existe hasta que hay sesion: el daemon
arrancaria en el boot y fallaria al abrir el panel hasta el login.

### 2. Unidad systemd con `User=`

Se mantiene el servicio de sistema (arranca en el boot, se reinicia solo, no
depende de la sesion) pero deja de ser root:

```ini
[Service]
User=__USER__
SupplementaryGroups=lcd-tuf
```

`__USER__` lo rellena `install.sh` con el usuario que lanzo la instalacion
(igual que ya hace con los demas marcadores). Consecuencias:

- `RuntimeDirectory=lcd-tuf` pasa a ser propiedad de ese usuario: el socket y
  la vista previa se crean con sus permisos, sin `chown` ni `chmod` de root.
- El socket de control queda en `0600` (mismo usuario dueno). Sobra toda la
  logica de `control_user` para separar root del usuario; se conserva por
  compatibilidad pero el camino normal es "mismo usuario".
- `ProtectSystem=full`, `NoNewPrivileges`, `PrivateTmp`, `UMask=0077` siguen
  valiendo. `ProtectHome` no se puede usar: la configuracion vive en el home
  por decision del proyecto.
- `ReadWritePaths=/run/lcd-tuf` se puede dejar o quitar: `RuntimeDirectory=`
  ya lo marca como escribible.

### 3. Rebind tras suspend/resume

`rebind_usbhid` ya devuelve `[]` si `geteuid() != 0`, asi que como usuario no
rompe nada, solo deja de recuperar el panel si el kernel desata las
interfaces al volver de suspender.

Dos opciones, en orden de preferencia:

1. **Medir primero**: comprobar en hardware si el kernel sigue desatando las
   interfaces. Si udev ya las re-ata al reenumerar, se borra el rebind y el
   problema desaparece.
2. Si sigue haciendo falta, mover el rebind a un helper de root puntual:
   `/usr/lib/systemd/system-sleep/50-lcd-tuf-rebind`, que en `post` ejecuta
   `python3 -m lcdtuf rebind` con el codigo de `/usr/lib/lcd-tuf`. Es un
   proceso de root de milisegundos, no un daemon. Requiere un subcomando
   `rebind` nuevo en la CLI (hoy la funcion solo se usa desde el motor).

### 4. Modo `install.sh --user` (opcional, para no usar root ni al instalar)

Sin tocar el modo actual:

- copia el paquete a `~/.local/lib/lcd-tuf` (del usuario, no de root)
- el wrapper `~/.local/bin/lcd-tuf` apunta ahi
- unidad en `~/.config/systemd/user/lcd-tuf.service` con
  `RuntimeDirectory=lcd-tuf` y `ExecStart=... --config ...`
- `systemctl --user enable --now lcd-tuf`
- para arrancar sin login: `loginctl enable-linger` (un `sudo`/polkit una vez)

Limite de este modo: las unidades de usuario no admiten
`SupplementaryGroups=`, asi que el usuario tiene que pertenecer al grupo
`lcd-tuf` (una vez, con `usermod -aG`, o valerse del `uaccess` de la sesion).
Por eso el modo recomendado sigue siendo el servicio de sistema con `User=`.

## Cambios por archivo

| Archivo | Cambio |
|---|---|
| `systemd/lcd-tuf.service` | `User=__USER__`, `SupplementaryGroups=lcd-tuf`; comentarios actualizados |
| `scripts/install.sh` | crear regla udev con grupo + `sysusers.d`; pasar `USER=` al render; (opcional) modo `--user` |
| `scripts/render-template.py` | sin cambios: ya sustituye marcadores arbitrarios |
| `lcdtuf/daemon.py` | ruta normal del socket en `0600`; simplificar mensajes de root; `_resolve_control_user` sigue como respaldo |
| `lcdtuf/protocol.py` | rebind detras de un subcomando o de una comprobacion explicita; docstring sin "requiere root" |
| `lcdtuf/cli.py` | subcomando `rebind` (si se elige el helper); `doctor` informa del grupo/acceso real |
| `docs/servicio.md`, `AGENTS.md` | describir el nuevo modelo de permisos |
| `tests/test_lcdtuf.py` | udev renderizado, unidad con `User=`, socket `0600`, rebind no-op sin root |

## Fases

1. **F1 - dispositivo**: regla udev con grupo + `sysusers.d`; probar que el
   usuario abre `/dev/hidraw*` sin root (`cat` del nodo, `lcd-tuf show`).
2. **F2 - daemon sin root**: `User=` + `SupplementaryGroups=`; ajustar socket
   y mensajes; tests de permisos. Verificar en hardware que la imagen sigue
   viva y que `apply` escribe el TOML como el usuario.
3. **F3 - suspend**: medir; quitar el rebind o anadirlo como hook de root.
4. **F4 - instalacion sin root** (opcional): `--user` + linger.
5. **F5 - documentacion**: `servicio.md`, `TROUBLESHOOTING.md`, `AGENTS.md`,
   `doctor`.

## Criterios de aceptacion

- `systemctl show -p User lcd-tuf` muestra el usuario, no `root`.
- `ps -o user= -p $(systemctl show -p MainPID --value lcd-tuf)` no es root.
- El panel se sigue actualizando tras reiniciar el servicio y tras suspender.
- `lcd-tuf gui` y `lcd-tuf status` funcionan sin `sudo`.
- El socket sigue siendo `0600` del usuario y `SO_PEERCRED` rechaza a otros.
- `install.sh` sin `--user` sigue siendo el camino por defecto y exige root
  solo para escribir en `/etc` y `/usr/lib`.

## Riesgos

- Si otro dispositivo comparte VID:PID, la regla udev tambien le da permisos;
  se acota con `ATTRS{bInterfaceNumber}` de las interfaces 0 y 1.
- Un `usermod -aG` no aplica a sesiones ya abiertas; por eso el servicio usa
  `SupplementaryGroups=` y el grupo solo se necesita para pruebas manuales.
- El modo `--user` con linger mantiene una sesion de usuario viva tras el
  logout; es comportamiento conocido de systemd, no del proyecto.
