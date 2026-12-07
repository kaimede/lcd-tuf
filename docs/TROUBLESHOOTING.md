# Guia de problemas conocidos

Problemas encontrados y resueltos con `lcd-show.py` en la pantalla del
ASUS TUF Gaming LC III 360 ARGB LCD (USB `0b05:1c7b`).

## Referencia rapida

| Sintoma | Causa | Solucion |
|---|---|---|
| `PermissionError: [Errno 13] Permission denied: '/dev/hidrawN'` | Faltan permisos para abrir el nodo hidraw (`root:root 0600`) | Ejecutar el script con `sudo` |
| `Error: No such file or directory` (ffmpeg, exit 254) | La ruta/nombre del archivo de imagen es incorrecta | Verificar que el archivo existe y usar su nombre exacto |
| La imagen se ve de cabeza | La foto viene rotada | Usar `--rotate 180` (o `90`/`270`) |
| Aparece `No ack from device (non-fatal, continuing...)` | El dispositivo no confirma cuadros rapidos en modo GIF | Normal: es informativo, no un fallo |
| El GIF se detiene y reinicia solo | La pantalla pierde la sesion (falta init periodico) | Ya corregido: el script reenvia el init en cada vuelta del GIF; actualizar el script |
| El GIF se para o va a saltos | Espera de ack de 0.25 s por cuadro en modo GIF | Corregido: en modo GIF el `ack-timeout` es 0 (sin espera); prueba con el script actual |
| `Image too large: ... exceeds 39 chunks` | Subir un JPEG grande tal cual con `--raw` | Dejar que ffmpeg lo convierta; quitar `--raw` |
| `--temps` no muestra un sensor (aparece `--`) | Ese sensor no existe en este hardware o no hay driver | Normal; ajustar las etiquetas en `read_temps()`/`render_temps_image()` |
| `--overlay` da error "needs an image" | Se olvido indicar la imagen de fondo | Añadir el path: `lcd-show.py foto.jpg --overlay` |
| `Image too large ... exceeds 39 chunks` con `--overlay` | Imagen de fondo con mucho detalle que no entra en 39 chunks | Usar foto mas simple o `-q:v` mas alto; o quitar `--overlay` |
| `error: the following arguments are required: image` o equivalente | Falta el archivo de imagen | Ver `--temps` si quieres temperaturas, o indicar la ruta de la imagen |
| `Driver=[none]` en `lsusb -t` y sin `/dev/hidraw*` | El driver `usbhid` quedo desatado tras un error de suspend/resume | Re-atar el driver (ver mas abajo) |
| La pantalla se queda en blanco tras unos segundos | El LCD no persiste la imagen | Mantener el script corriendo (bucle de re-envio) |

## Re-atar el driver USB tras suspend/resume

**El daemon lo hace solo.** Como corre como root, detecta que los nodos
hidraw han desaparecido y vuelve a atar las interfaces al driver `usbhid`
(`Interfaces re-atadas a usbhid: 8-10:1.0, 8-10:1.1` en el journal). Solo
tienes que re-atarlo a mano si el daemon no esta corriendo.

Tras un error de resume (p. ej. `xHC error in resume`, USB `8-10`) las
interfaces quedan sin driver y desaparecen los hidraw:

```bash
echo -n "8-10:1.0" | sudo tee /sys/bus/usb/drivers/usbhid/bind
echo -n "8-10:1.1" | sudo tee /sys/bus/usb/drivers/usbhid/bind
```

Verificar:

```bash
lsusb -t
ls /dev/hidraw8 /dev/hidraw9
```

## ¿La imagen se borra con el modo `--once`?

Sí, es esperado: el modo `--once` sube la imagen una sola vez y el script
termina; al dejar de recibir datos la pantalla se limpia sola. Para mantenerla
encendida deja el script en bucle (sin `--once`).

## El GIF no se anima

- Si pasas una imagen estatica (JPG/PNG), no se movera: el modo `--gif` solo
  aporta algo si el archivo es una animacion real.
- Un GIF debe reproducirse con `--gif`:

```bash
sudo python3 ~/Documentos/lcd-tuf/lcd-show.py animacion.gif --gif
```

- Si se ve "a saltos" o cortado, el cuadro tarda demasiado en convertirse.
  Opciones: GIF mas pequeños, o editar el delay minimo del script.

## Mensajes de "No ack" en modo GIF

El dispositivo confirma el primer envio de cada sesion y luego no responde a
los cuadros rapidos. Es informativo: los cuadros si se dibujan. Para silenciar
las primeras 3 lineas de aviso se pueden ajustar `failures <= 3` en
`lcd-show.py`, o usar `--ack-timeout 0` para no esperar confirmacion.
## La interfaz grafica no abre el dispositivo

Es normal: la GUI no abre `/dev/hidraw*`, solo habla con el daemon por el
socket `/run/lcd-tuf/control.sock`. Si el daemon no esta corriendo, la GUI lo
indica ("daemon detenido") y el boton "Iniciar servicio" lo arranca (pide
contrasena). El servicio systemd corre como root justamente para poder abrir
los nodos del refrigerador.

## El servicio no arranca

```bash
systemctl status lcd-tuf
journalctl -u lcd-tuf -n 50
```

Causas habituales: `config.toml` con error de sintaxis (compruebalo con
`./lcd-tuf doctor`), o un `[source] path` que no existe.

## El socket no existe

El daemon lo crea en `[daemon] socket_path` (`/run/lcd-tuf/control.sock` por
defecto). El directorio `/run/lcd-tuf` lo crea la unidad systemd
(`RuntimeDirectory=lcd-tuf`).
