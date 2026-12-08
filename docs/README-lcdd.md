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

El autor **borro el repositorio** tras documentar el protocolo. No fue un
proyecto abandonado por falta de interes: se elimino de forma deliberada.

En este repositorio no se ha ejecutado nunca codigo de ese proyecto, ni se ha
copiado de el. Lo unico que se ha reutilizado es el **conocimiento factual
sobre el protocolo**: los bytes del paquete de sesion, el formato de las
cabeceras de los chunks, la constante del ack, los limites de tamano y el
comando de ffmpeg que produce un JPEG que el panel acepta.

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

## Donde esta el detalle

- [docs/protocol.md](protocol.md): los hechos del protocolo, con las
  verificaciones hechas contra este panel concreto.
- [docs/servicio.md](servicio.md): como esta organizado el servicio de este
  proyecto.
- [docs/TROUBLESHOOTING.md](TROUBLESHOOTING.md): problemas reales y como se
  resolvieron.
