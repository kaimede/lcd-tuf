# Origen: el proyecto `lcdd`

Este documento no es la documentacion de este proyecto, es una nota sobre de
donde viene lo que aqui se hace. La explica porque el protocolo del panel
LCD del refrigerador no estaba documentado por el fabricante y hubo que
deducirlo.

## Que era `lcdd`

[`lcdd`](https://github.com/BeiyanYunyi/lcdd) fue un proyecto de **BeiyanYunyi**
que sededico a Averiguar como el software de ASUS habla con el panel LCD de
un refrigerador liquido, y a escribir las herramientas que sustituyeran al
software de Windows.

El proyecto empezo como un analisis de captura USB (`aura.pcapng`). Con esa
captura se reconstruyeron las rafagas de imagen, se replayaron sesiones
capturadas contra el dispositivo, y de ahi salio un servicio nativo en Rust
que mantenia una imagen de 320x320 en el panel con un dashboard opcional.

Lo que se publico:

- Analisis y decodificacion de la captura USB.
- Herramientas en Python para inspeccionar la captura y hacer replay.
- Un servicio en Rust para el runtime.
- Notas del protocolo y del diseno del servicio.

## Que paso con el repositorio

El repositorio **sigue existiendo** y esta bajo licencia AGPL-3.0, aunque
parece abandonado: el ultimo commit es de septiembre de 2026 y tiene una
estrella y un fork. No es un proyecto abandonado por falta de interes, pero
tampoco esta en desarrollo activo.

Por eso este proyecto usa tambien **AGPL-3.0**: es la misma licencia del
upstream, asi que no hay ninguna duda de compatibilidad.

En este repositorio no se ha ejecutado nunca codigo de ese proyecto, ni se ha
copiado de el. Lo unico que se ha reutilizado es el **conocimiento factual
sobre el protocolo**: los bytes del paquete de sesion, el formato de las
cabeceras de los chunks, la constante del ack, los limites de tamano y el
comando de ffmpeg que produce un JPEG que el panel acepta.

## Lo que aporto la comunidad

Ademas de `lcdd`, el protocolo esta documentado por otras dos fuentes
públicas, y este proyecto se apoya en las dos:

- [`usb-rea`](https://github.com/emirmrkaljevic/usb-rea) (emirmrkaljevic):
  herramienta que infiere el protocolo de un dispositivo USB a partir de
  capturas de su app de fabricante. Tiene un **caso de estudio de este mismo
  panel** (`0b05:1c7b`) con una captura USBPcap real de Windows, y de ahi
  sale el detalle de que el byte 4 del paquete de sesion es el **brillo**.
- El **issue #936 de liquidctl**: peticion de soporte para este modelo
  exacto. Ahi otro desarrollador (Flying-Flat) compartio su propia captura
  y un prototipo en Rust.

Ninguno de los dos implementa una herramienta completa para este panel con
interfaz grafica y dashboard de temperaturas, que es lo que aporta este
proyecto.

## Como se ha reimplementado

Todo el runtime de aqui esta escrito desde cero en Python, sin binarios
compilados ni lineas del proyecto original:

| Pieza | Aqui |
|---|---|
| Descubrimiento y escritura HID | `lcdtuf/protocol.py` |
| Conversion de imagenes y JPEG compatible | `lcdtuf/imaging.py` |
| Lectura de sensores | `lcdtuf/sensors.py` |
| Dashboard y barra superpuesta | `lcdtuf/dashboard.py` |
| Configuracion TOML | `lcdtuf/config.py` |
| Motor de envio con reconexion | `lcdtuf/engine.py` |
| Daemon con socket de control | `lcdtuf/daemon.py` |
| Interfaz grafica GTK4 | `lcdtuf/gui.py` |
| CLI | `lcdtuf/cli.py` |

El servicio en Rust de `lcdd` no se ha portado. Se decidio Python despues de
medir: el troceado HID cuesta microsegundos, la preparacion de imagen unos
20 ms y el render del dashboard unos 30 ms, frente a un delay minimo del
panel de 50 ms. El Python queda por debajo del piso del hardware, asi que
no hay ganancia real al usar un lenguaje compilado, y ffmpeg (que es C) ya
hace el trabajo pesado.

El prototipo en Rust de Flying-Flat (issue #936 de liquidctl) y el caso de
estudio de usb-rea son el camino que si sigue otra gente con este panel.
Aportan datos valiosos, pero ninguno de los dos da una aplicacion completa
con daemon, interfaz grafica y dashboard de temperaturas.

## Donde esta el detalle

- [docs/protocol.md](protocol.md): los hechos del protocolo, con las
  verificaciones hechas contra este panel concreto.
- [docs/servicio.md](servicio.md): como esta organizado el servicio de este
  proyecto.
- [docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md): problemas reales y como se
  resolvieron.
