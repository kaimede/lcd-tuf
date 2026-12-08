# Comentario para el issue #936 de liquidctl

Este fichero contiene el texto listo para publicar en
<https://github.com/liquidctl/liquidctl/issues/936>.

Publicarlo es opcional: el repo ya es publico y la gente que busca este
dispositivo lo encuentra por el buscador de GitHub. Pero comentar en el issue
es la via directa a las personas que ya estan buscando el soporte para este
panel.

**Como publicarlo:** abre el issue, pulsa "Comment", y pega el bloque de
abajo. Revisa el texto antes: sale en tu nombre.

---

## Suggested comment

Hi! I own the **ASUS TUF Gaming LC III 360 ARGB LCD** (`0b05:1c7b`) and I
have been working on the same protocol on Linux. There is a working
implementation here that might be useful for this issue:

**https://github.com/kaimede/lcd-tuf**

It is a standalone tool (AGPL-3.0), not a liquidctl driver, so it does not
conflict with liquidctl's scope. It does have the LCD side covered:

- static images, animated GIFs, live temperature dashboard
- a systemd daemon that keeps the screen alive and reconnects by itself
- a GTK4 GUI plus a CLI
- **screen brightness**, which I do not think has been mentioned here yet

On the brightness: the 5th byte of the 440-byte init packet is the panel
brightness in percent. I confirmed it on my unit with `0x00` (off),
`0x32` (50%) and `0x64` (100%), and it matches what @emirmrkaljevic
described in the usb-rea case study. Because brightness travels in the init
packet, it can be changed live without touching the content being displayed.

Some protocol facts I verified on real hardware, in case they are useful:

- init packet: 440 bytes, prefix `12 01 00 80 <brightness> 00 00 00`, rest
  zero
- image upload: 1024-byte HID reports on EP `0x03`, 4-byte header +
  1020 bytes of payload. First header is `08 <count> 00 80`, continuation
  headers are `08 <index> 00 00`
- ack: 16 bytes, `08 81 00 ...`, on EP `0x84`. It arrives after a burst,
  not after every chunk, and it does **not** arrive at all when frames are
  sent faster than the panel can process them (GIF mode at ~50 ms/frame).
  That is not a failure - the frames still get drawn.
- the panel does not persist the image, so it has to be re-uploaded
  continuously
- max **39 chunks** (~39 KB of JPEG) per image
- the JPEG must be 320x320 baseline, and not every baseline JPEG works.
  This is the converter that is verified to work on my unit:

```bash
ffmpeg -y -i input.png -frames:v 1 \
  -vf scale=320:320 -c:v mjpeg -pix_fmt yuvj420p \
  -huffman default -q:v 2 output.jpg
```

A plain `-q:v 12` without the explicit `-c:v mjpeg -pix_fmt yuvj420p
-huffman default` produces a file the panel rejects, and the difference is
not only `pix_fmt`: the rejected file also uses a shorter non-default
Huffman block and different SOF0 component descriptors.

If anyone wants to turn this into a liquidctl driver, I am happy to help -
the protocol side is the hard part and it is already written down in
[docs/protocol.md](https://github.com/kaimede/lcd-tuf/blob/main/docs/protocol.md).

Also worth noting: my unit had the same "LCD freezes after S3 suspend"
problem mentioned in the ROG forums. The kernel leaves the HID interfaces
unbound and the `hidraw` nodes disappear; re-binding them to `usbhid`
fixes it, which is what the daemon in my project does automatically.

Happy to share the USBPcap capture I made under Windows if that helps
anyway - it is what the brightness byte was decoded from.
