#!/usr/bin/env bash
# Re-ata las interfaces HID del refrigerador al volver de una suspension.
#
# Lo ejecuta systemd al reanudar (system-sleep), como root y durante unos
# milisegundos: el daemon deja de necesitar ser root para esto, porque el
# re-atar escribe en /sys y ahi solo root puede.
#
# Es opcional: primero hay que comprobar si el kernel sigue desatando las
# interfaces. Si no lo hace, este helper no hace falta.

export PYTHONPATH="__LIBDIR__"
exec "__PYTHON__" -m lcdtuf rebind
