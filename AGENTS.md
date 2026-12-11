# AGENTS.md

Control del LCD del refrigerador ASUS TUF Gaming LC III 360 ARGB (USB `0b05:1c7b`)
en Linux: nucleo Python sin dependencias externas, daemon systemd, CLI y GUI GTK4.

## Setup commands

- Install deps: no hay gestor de paquetes (sin `pyproject.toml`); el nucleo solo usa la
  libreria estandar. La GUI necesita `gi` (PyGObject) del sistema.
- Install service: `sudo ./scripts/install.sh` (unidad systemd + acceso en el menu;
  `--udev` anade la regla de permisos sin root)
- Uninstall service: `sudo ./scripts/uninstall.sh`
- Start dev: `./lcd-tuf <show|daemon|gui|status|stop|doctor|init>` o `python3 -m lcdtuf <subcomando>`
- Build: no aplica (se ejecuta desde el checkout)
- Test: `python3 -m unittest discover -s tests -v`
- Lint: no hay linter ni formateador configurado
- Typecheck: no hay typechecker configurado (las firmas usan type hints)
- Estado del servicio: `systemctl status lcd-tuf` / `systemctl restart lcd-tuf`

## Project layout

- `lcdtuf/` — paquete Python: `protocol.py` (paquetes HID), `imaging.py` (JPEG 320x320),
  `sensors.py` (`/proc` y `/sys`), `dashboard.py` (tarjeta de temperaturas),
  `engine.py` (envio y reconexion), `config.py`, `daemon.py`, `client.py`, `cli.py`, `gui.py`
- `lcd-tuf` — lanzador bash que resuelve el repo (funciona desde `~/.local/bin`)
- `config.toml` — configuracion del daemon/GUI; se recarga sola cuando cambia en disco
- `systemd/` — `lcd-tuf.service` (plantilla con el placeholder `__REPO__`)
- `scripts/` — `install.sh`, `uninstall.sh`, `lcd-tuf.desktop`
- `tests/` — `test_lcdtuf.py`, tests `unittest` del nucleo
- `docs/` — `protocol.md`, `servicio.md`, `TROUBLESHOOTING.md`, notas de origen
- `lcd-show.py` — script original previo al empaquetado (se conserva por historial)

## Code style

- Python 3.14, `from __future__ import annotations`, type hints en firmas publicas
- Documentacion y comentarios en espanol, sin tildes ni enye, para que el terminal no se rompa;
  codigo e identificadores en ingles
- Cabecera obligatoria en cada modulo nuevo:
  ```python
  # Copyright (C) 2026 Luis
  # SPDX-License-Identifier: AGPL-3.0-or-later
  ```
- Solo la libreria estandar en el nucleo (`tomllib`, `socket`, `select`); la GUI es la unica
  que usa `gi`
- El nucleo no importa la GUI ni la CLI: la GUI usa `gi`, y la CLI y el daemon usan el nucleo
- Sin linter ni formateador: sigue el estilo del archivo que edites (lineas de ~95 chars)

## Testing instructions

- Unit tests: `python3 -m unittest discover -s tests -v` (`unittest`, 27 tests en
  `tests/test_lcdtuf.py`)
- E2E tests: no hay suite automatizada; la verificacion real es sobre hardware
- Los tests no tocan el dispositivo real: usan `tempfile` y stubs
- Anade un test por cada comportamiento nuevo, en `tests/test_lcdtuf.py`
- Todo test debe pasar antes de commitear

## PR & commit conventions

- Rama desde `main`; nunca push directo a `main`
- Commit message: frases en imperativo en ingles con mayuscula inicial, segun el estilo actual
  del repo (`Add panel brightness control`, `Fix dashboard layout overflow`)
- Un commit por cambio logico

## Convenciones del proyecto

- El protocolo del panel no esta documentado por el fabricante: `docs/protocol.md` es la
  fuente de verdad y sus datos fueron verificados en hardware real
- El servicio corre como root porque `/dev/hidraw*` lo requiere. Sin root: regla udev en
  `/etc/udev/rules.d/70-lcd-tuf.rules`
- La GUI se comunica con el daemon por socket UNIX en `/run/lcd-tuf/control.sock`;
  el daemon sigue vivo si el cliente se desconecta
- `systemd/lcd-tuf.service` y `scripts/lcd-tuf.desktop` son plantillas con `__REPO__`
  (y `__PYTHON__` / `__BIN__`); `scripts/install.sh` las sustituye al instalar
- El proyecto es portable: nada de rutas absolutas ni nombres de usuario en el repo.
  `config.toml` usa rutas relativas a su propio directorio y `[daemon].control_user`
  vacio (el daemon lo deduce del propietario del TOML). `lcd-tuf init` rellena lo
  que falte para la maquina en la que se instala

## Security

- Nunca commitees secretos ni claves; `config.toml` esta en el repo y es configurable
- `config.toml` puede contener rutas absolutas si el usuario las pone a mano
  (`[source].path`); por defecto son relativas al directorio del TOML
- Los scripts de `scripts/` escriben en `/etc` y necesitan root: ejecuta `sudo` solo cuando
  el usuario lo pida
