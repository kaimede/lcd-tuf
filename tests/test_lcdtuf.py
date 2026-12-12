"""Pruebas basicas del nucleo de lcd-tuf.

    python3 -m unittest discover -s tests -v
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lcdtuf import config as config_mod
from lcdtuf import dashboard, imaging, sensors
from lcdtuf.protocol import (
    ACK_SIGNATURE,
    BULK_LEN,
    INIT_LEN,
    INIT_PACKET,
    MAX_CHUNKS,
    PAYLOAD_LEN,
    build_init_packet,
    prepare_packets,
)

REPO = Path(__file__).resolve().parent.parent


class TestProtocol(unittest.TestCase):
    def test_init_packet(self):
        self.assertEqual(len(INIT_PACKET), INIT_LEN)
        self.assertEqual(INIT_PACKET[:5], bytes([0x12, 0x01, 0x00, 0x80, 0x64]))

    def test_build_init_packet_brightness(self):
        # El byte 4 del init es el brillo en porcentaje.
        self.assertEqual(build_init_packet(50)[4], 0x32)
        self.assertEqual(build_init_packet(0)[4], 0x00)
        self.assertEqual(build_init_packet(100)[4], 0x64)
        self.assertEqual(build_init_packet(100)[:4], bytes([0x12, 0x01, 0x00, 0x80]))
        self.assertEqual(len(build_init_packet(50)), INIT_LEN)

    def test_build_init_packet_clamps(self):
        self.assertEqual(build_init_packet(-10)[4], 0)
        self.assertEqual(build_init_packet(999)[4], 100)

    def test_ack_signature(self):
        self.assertEqual(len(ACK_SIGNATURE), 16)
        self.assertEqual(ACK_SIGNATURE[:2], bytes([0x08, 0x81]))

    def test_prepare_packets_headers(self):
        data = bytes(range(256)) * 20
        packets = prepare_packets(data)
        self.assertEqual(len(packets), -(-len(data) // PAYLOAD_LEN))
        self.assertEqual(packets[0][:2], bytes([0x08, len(packets)]))
        self.assertEqual(packets[0][2:4], bytes([0x00, 0x80]))
        for i, packet in enumerate(packets[1:], start=1):
            self.assertEqual(packet[:2], bytes([0x08, i]))
            self.assertEqual(packet[2:4], bytes([0x00, 0x00]))

    def test_prepare_packets_padding(self):
        packets = prepare_packets(b"\xff\xd8abc")
        self.assertEqual(len(packets), 1)
        self.assertEqual(len(packets[0]), BULK_LEN)
        self.assertEqual(packets[0][4:9], b"\xff\xd8abc")

    def test_payload_is_preserved(self):
        data = bytes(range(256)) * 10
        packets = prepare_packets(data)
        joined = b"".join(p[4:] for p in packets)
        self.assertEqual(joined[:len(data)], data)

    def test_too_large(self):
        with self.assertRaises(ValueError):
            prepare_packets(b"0" * (MAX_CHUNKS * PAYLOAD_LEN + 1))


class TestConfig(unittest.TestCase):
    def test_defaults(self):
        config = config_mod.default_config()
        self.assertEqual(config["device"]["product_id"], 0x1C7B)
        self.assertIn(config["display"]["mode"], config_mod.MODES)
        self.assertEqual(config_mod.validate_config(config), [])

    def test_roundtrip(self):
        config = config_mod.default_config()
        config["source"]["path"] = "/tmp/ejemplo.png"
        config["display"]["mode"] = "temps"
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            config_mod.save_config(path, config)
            loaded = config_mod.load_config(path)
        self.assertEqual(loaded["source"]["path"], "/tmp/ejemplo.png")
        self.assertEqual(loaded["display"]["mode"], "temps")
        self.assertEqual(loaded["device"]["product_id"], 0x1C7B)

    def test_invalid_config(self):
        config = config_mod.default_config()
        config["display"]["mode"] = "inventado"
        config["source"]["rotate_degrees"] = 45
        problems = config_mod.validate_config(config)
        self.assertEqual(len(problems), 2)

    def test_hex_preserved_on_save(self):
        config = config_mod.default_config()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            config_mod.save_config(path, config)
            text = path.read_text()
        self.assertIn("0xb05", text)
        self.assertIn("0x1c7b", text)

    def test_comments_are_preserved(self):
        try:
            import tomlkit  # noqa: F401
        except ImportError:
            self.skipTest("tomlkit no instalado")
        config = config_mod.default_config()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.toml"
            path.write_text("# mi comentario\n[device]\n# otro\nvendor_id = 0x0b05\n")
            config_mod.save_config(path, config)
            text = path.read_text()
        self.assertIn("# mi comentario", text)
        self.assertIn("# otro", text)
        self.assertIn("0x0b05", text)

    def test_basedir_cwd(self):
        config = config_mod.default_config()
        config["basedir"] = "cwd"
        config["source"]["path"] = "./screen.jpg"
        resolved = config_mod.resolve_source_path(config, REPO / "config.toml")
        self.assertEqual(resolved, (Path.cwd() / "screen.jpg").resolve())

    def test_basedir_config_dir_real(self):
        config = config_mod.default_config()
        config["basedir"] = "config_dir_real"
        config["source"]["path"] = "./screen.jpg"
        resolved = config_mod.resolve_source_path(config, REPO / "config.toml")
        self.assertEqual(resolved, (REPO / "screen.jpg").resolve())

    def test_resolve_source_path(self):
        config = config_mod.default_config()
        config["source"]["path"] = "./screen.jpg"
        resolved = config_mod.resolve_source_path(config, REPO / "config.toml")
        self.assertEqual(resolved, (REPO / "screen.jpg").resolve())


class TestPortabilidad(unittest.TestCase):
    """El proyecto tiene que funcionar en cualquier maquina."""

    def test_repo_config_sin_rutas_absolutas(self):
        texto = (REPO / "config.toml").read_text(encoding="utf-8")
        self.assertNotIn("/home/", texto)
        self.assertNotIn("luis", texto)

    def test_lanzador_del_repo_no_es_plantilla(self):
        """El instalador no debe machacar el lanzador del repositorio.

        Es lo que pasaba cuando ~/.local/bin/lcd-tuf era un enlace simbolico
        a este fichero: la redireccion seguia el enlace y dejaba aqui la
        plantilla sin sustituir.
        """
        import os

        texto = (REPO / "lcd-tuf").read_text(encoding="utf-8")
        self.assertNotIn("__REPO__", texto)
        self.assertNotIn("__PYTHON__", texto)
        self.assertTrue(os.access(REPO / "lcd-tuf", os.X_OK))

    def test_las_plantillas_conservan_sus_placeholders(self):
        unit = (REPO / "systemd/lcd-tuf.service").read_text(encoding="utf-8")
        self.assertIn("__LIBDIR__", unit)
        self.assertIn("__CONFIG__", unit)
        self.assertIn("__PYTHON__", unit)
        # Ninguna ruta del checkout ni del home se hornea en la plantilla:
        # las rutas las pone el instalador.
        self.assertNotIn("/home/", unit)
        self.assertNotIn(str(REPO), unit)
        desktop = (REPO / "scripts/lcd-tuf.desktop").read_text(encoding="utf-8")
        self.assertIn("__BIN__", desktop)

    def test_icono_del_lanzador(self):
        """El lanzador debe usar el icono propio, no uno generico."""
        from PIL import Image

        desktop = (REPO / "scripts/lcd-tuf.desktop").read_text(encoding="utf-8")
        self.assertIn("Icon=lcd-tuf", desktop)
        svg = REPO / "assets/lcd-tuf.svg"
        png = REPO / "assets/lcd-tuf.png"
        self.assertTrue(svg.exists())
        self.assertTrue(png.exists())
        with Image.open(png) as imagen:
            self.assertEqual(imagen.size, (128, 128))

    def test_portable_path_relativa(self):
        from lcdtuf.cli import _portable_path

        base = Path("/tmp/lcdtuf-base")
        self.assertEqual(_portable_path(base / "gamer.gif", base), "./gamer.gif")
        self.assertEqual(_portable_path(Path("/otro/lugar.jpg"), base),
                         "/otro/lugar.jpg")

    def test_control_user_se_deduce_del_toml(self):
        import getpass
        import os

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[daemon]\ncontrol_user = ""\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            usuario = daemon._resolve_control_user()
            if os.geteuid() == 0:
                # Con el TOML de root no hay usuario que deducir.
                self.assertEqual(usuario, "")
            else:
                self.assertEqual(usuario, getpass.getuser())

    def test_control_user_explicito_manda(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config = config_mod.default_config()
            config["daemon"]["control_user"] = "alguien"
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            self.assertEqual(daemon._resolve_control_user(), "alguien")

    def test_socket_propietario_del_usuario(self):
        import os
        import socket
        import stat

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            servidor = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            servidor.bind(str(socket_path))
            servidor.close()
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[daemon]\ncontrol_user = ""\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._apply_socket_permissions()
            modo = stat.S_IMODE(os.stat(socket_path).st_mode)
            if os.geteuid() == 0:
                # Con el TOML de root no hay usuario que deducir: el socket
                # se queda solo para root.
                self.assertEqual(modo, 0o600)
            else:
                self.assertEqual(modo, 0o660)

    def test_socket_nunca_queda_escribible_para_cualquiera(self):
        """Regresion: el fallback no puede dejar el socket en 0666."""
        import os
        import socket
        import stat

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            servidor = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            servidor.bind(str(socket_path))
            servidor.close()
            config_path = Path(tmp) / "config.toml"
            # Un usuario que no existe: el chown falla y entra el fallback.
            config_path.write_text(
                '[daemon]\ncontrol_user = "usuario-inexistente-12345"\n',
                encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._apply_socket_permissions()
            modo = stat.S_IMODE(os.stat(socket_path).st_mode)
            self.assertEqual(modo & 0o007, 0,
                             "otros no deben tener acceso al socket")
            self.assertNotEqual(modo & 0o006, 0o006,
                                "el socket no puede ser escribible por otros")

    def test_el_socket_nace_solo_para_el_dueno(self):
        """La ventana entre bind() y chmod() no debe abrir el socket."""
        import os
        import socket
        import stat

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            servidor = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                daemon._bind_control_socket(servidor)
                modo = stat.S_IMODE(os.stat(socket_path).st_mode)
                self.assertEqual(modo, 0o600)
            finally:
                servidor.close()

    def test_no_se_arranca_si_ya_hay_un_daemon(self):
        """Un segundo daemon no puede robarle el socket al primero."""
        import socket

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            primero = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            primero.bind(str(socket_path))
            primero.listen(1)
            try:
                config = config_mod.default_config()
                daemon = daemon_mod.LcdDaemon(
                    config, None,
                    socket_path=socket_path,
                    runtime_dir=Path(tmp),
                    preview_path=Path(tmp) / "preview.png",
                )
                self.addCleanup(daemon.engine.close)
                with self.assertRaises(RuntimeError):
                    daemon._start_control_server()
            finally:
                primero.close()

    def test_stop_no_borra_el_socket_de_otro(self):
        import socket

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._start_control_server()
            # Otro proceso ocupa el sitio del socket.
            socket_path.unlink()
            otro = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            otro.bind(str(socket_path))
            otro.listen(1)
            try:
                daemon.stop()
                self.assertTrue(socket_path.exists(),
                                "no debe borrar el socket de otro daemon")
            finally:
                otro.close()

    def test_solo_el_usuario_de_control_puede_hablar(self):
        import os

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[daemon]\ncontrol_user = ""\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            uid = os.geteuid()
            otro = 1 if uid == 0 else uid + 1
            # root siempre puede; el usuario de control tambien.
            self.assertTrue(daemon._peer_allowed(0))
            self.assertTrue(daemon._peer_allowed(uid))
            self.assertFalse(daemon._peer_allowed(otro))

    def test_el_socket_responde_al_usuario_autorizado(self):
        import getpass
        import json
        import socket
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            config = config_mod.default_config()
            config["daemon"]["control_user"] = getpass.getuser()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._start_control_server()
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cliente:
                    cliente.settimeout(5.0)
                    cliente.connect(str(socket_path))
                    cliente.sendall(b'{"cmd": "ping"}\n')
                    datos = b""
                    while b"\n" not in datos:
                        trozo = cliente.recv(4096)
                        if not trozo:
                            break
                        datos += trozo
                respuesta = json.loads(datos.decode("utf-8").splitlines()[0])
                self.assertTrue(respuesta.get("ok"))
            finally:
                daemon.stop()

    def test_el_respaldo_toml_no_inyecta_tablas(self):
        import tomllib

        texto = config_mod.dumps_toml({
            "daemon": {"socket_path": "/tmp/x.sock"},
            "y\n[daemon": {"socket_path": "/tmp/atacado.sock"},
            "clave.con.punto": 1,
        })
        datos = tomllib.loads(texto)
        self.assertEqual(datos["daemon"]["socket_path"], "/tmp/x.sock")
        # La clave con salto de linea se queda dentro de su tabla.
        self.assertIn("y\n[daemon", datos)
        self.assertEqual(datos["y\n[daemon"]["socket_path"],
                         "/tmp/atacado.sock")
        # Una clave con punto es una clave, no una tabla anidada.
        self.assertEqual(datos["clave.con.punto"], 1)

    def test_las_claves_desconocidas_se_rechazan(self):
        problemas = config_mod.validate_config_keys({
            "display": {"mode": "image", "brightness": 50},
        })
        self.assertEqual(problemas, [])
        problemas = config_mod.validate_config_keys({
            "inventada": {"x": 1},
            "display": {"clave_inventada": 2},
        })
        self.assertEqual(len(problemas), 2)

    def test_apply_rechaza_claves_desconocidas(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[display]\nmode = "image"\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            respuesta = daemon._apply({
                "daemon": {"socket_path": "/tmp/atacado.sock"},
                "inventada": {"x": 1},
            })
            self.assertFalse(respuesta["ok"])
            self.assertIn("Seccion desconocida", respuesta["error"])
            # El TOML en disco no se toca.
            self.assertNotIn("atacado", config_path.read_text(encoding="utf-8"))

    def test_la_vista_previa_no_sale_del_runtime_dir(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "run"
            fuera = Path(tmp) / "fuera" / "preview.png"
            config = config_mod.default_config()
            config["daemon"]["preview_path"] = str(fuera)
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=runtime / "control.sock",
                runtime_dir=runtime,
                preview_path=fuera,
            )
            self.addCleanup(daemon.engine.close)
            self.assertEqual(daemon.preview_path, runtime / "preview.png")
            # Y el motor no crea directorios fuera del runtime_dir.
            self.assertEqual(daemon.engine.preview_path,
                             runtime / "preview.png")
            imagen = Path(tmp) / "panel.png"
            from PIL import Image

            Image.new("RGB", (320, 320)).save(imagen)
            daemon.engine._write_preview(imagen)
            self.assertTrue((runtime / "preview.png").exists())
            self.assertFalse(fuera.parent.exists())

    def test_la_vista_previa_dentro_del_runtime_dir_se_respeta(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "run"
            dentro = runtime / "preview.png"
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=runtime / "control.sock",
                runtime_dir=runtime,
                preview_path=dentro,
            )
            self.addCleanup(daemon.engine.close)
            self.assertEqual(daemon.preview_path, dentro)

    def test_una_peticion_enorme_se_rechaza(self):
        import getpass
        import json
        import socket

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            config = config_mod.default_config()
            config["daemon"]["control_user"] = getpass.getuser()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._start_control_server()
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cliente:
                    cliente.settimeout(10.0)
                    cliente.connect(str(socket_path))
                    # Mas de 1 MB sin salto de linea.
                    try:
                        cliente.sendall(b'{"cmd": "ping", "x": "' +
                                        b"a" * 1_100_000)
                    except (BrokenPipeError, ConnectionResetError):
                        # El daemon ya rechazo y cerro: es lo esperado.
                        pass
                    datos = b""
                    while b"\n" not in datos:
                        trozo = cliente.recv(4096)
                        if not trozo:
                            break
                        datos += trozo
                respuesta = json.loads(datos.decode("utf-8").splitlines()[0])
                self.assertFalse(respuesta["ok"])
                self.assertIn("demasiado grande", respuesta["error"])
            finally:
                daemon.stop()

    def test_una_peticion_con_datos_de_mas_se_rechaza(self):
        import getpass
        import json
        import socket

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            socket_path = Path(tmp) / "control.sock"
            config = config_mod.default_config()
            config["daemon"]["control_user"] = getpass.getuser()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=socket_path,
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._start_control_server()
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as cliente:
                    cliente.settimeout(10.0)
                    cliente.connect(str(socket_path))
                    cliente.sendall(b'{"cmd": "ping"}\n{"cmd": "shutdown"}\n')
                    datos = b""
                    while b"\n" not in datos:
                        trozo = cliente.recv(4096)
                        if not trozo:
                            break
                        datos += trozo
                respuesta = json.loads(datos.decode("utf-8").splitlines()[0])
                self.assertFalse(respuesta["ok"])
                self.assertIn("datos de mas", respuesta["error"])
            finally:
                daemon.stop()

    def test_hay_un_tope_de_clientes_concurrentes(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            for _ in range(daemon_mod.MAX_CLIENTS):
                self.assertTrue(daemon._client_slots.acquire(blocking=False))
            self.assertFalse(daemon._client_slots.acquire(blocking=False))

    def test_el_socket_no_puede_mover_el_runtime_dir(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                '[daemon]\nruntime_dir = "%s"\n' % (Path(tmp) / "run"),
                encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "run" / "control.sock",
                runtime_dir=Path(tmp) / "run",
                preview_path=Path(tmp) / "run" / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            respuesta = daemon._apply({
                "daemon": {"runtime_dir": "/tmp/atacado"},
            })
            self.assertFalse(respuesta["ok"])
            self.assertIn("despliegue", respuesta["error"])

    def test_el_runtime_dir_fuera_de_run_no_se_usa(self):
        import os

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config = config_mod.default_config()
            config["daemon"]["runtime_dir"] = "/tmp/atacado"
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=None,
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            if os.geteuid() == 0:
                # Como root, solo se acepta un runtime_dir bajo /run.
                self.assertEqual(daemon.runtime_dir,
                                 Path(daemon_mod.DEFAULT_RUNTIME_DIR))
            else:
                self.assertEqual(daemon.runtime_dir, Path("/tmp/atacado"))

    def test_apply_parcial_no_pisa_las_ediciones_manuales(self):
        """El apply solo debe tocar las claves que se le envian."""
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                '[display]\nmode = "image"\n'
                '[dashboard]\ntemperature_unit = "celsius"\n',
                encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            # El usuario edita el TOML a mano y el daemon recarga.
            config_path.write_text(
                '[display]\nmode = "image"\n'
                '[dashboard]\ntemperature_unit = "fahrenheit"\n',
                encoding="utf-8")
            daemon._reload()
            # La GUI (arrancada antes) envia solo lo que cambio.
            respuesta = daemon._apply({"display": {"mode": "gif"}})
            self.assertTrue(respuesta["ok"], respuesta.get("error"))
            self.assertEqual(daemon.config["dashboard"]["temperature_unit"],
                             "fahrenheit")
            self.assertEqual(daemon.config["display"]["mode"], "gif")

    def test_read_exact_no_devuelve_una_lectura_parcial(self):
        """Con 2 de 16 bytes, no puede devolver: tiene que esperar."""
        import os

        from lcdtuf import protocol

        r, w = os.pipe()
        try:
            os.write(w, b"\x08\x81")
            with self.assertRaises(TimeoutError):
                protocol.read_exact(r, 16, timeout=0.3)
        finally:
            os.close(r)
            os.close(w)

    def test_read_exact_reune_los_bytes_por_partes(self):
        import os
        import threading
        import time

        from lcdtuf import protocol

        r, w = os.pipe()
        try:
            os.write(w, b"\x08\x81")

            def escribir():
                time.sleep(0.05)
                os.write(w, b"\x00" * 14)

            hilo = threading.Thread(target=escribir)
            hilo.start()
            datos = protocol.read_exact(r, 16, timeout=3.0)
            hilo.join()
            self.assertEqual(len(datos), 16)
            self.assertEqual(datos[:2], b"\x08\x81")
        finally:
            os.close(r)
            os.close(w)

    def test_init_rellena_lo_que_falta(self):
        import argparse

        from lcdtuf import cli

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                'basedir = "config_dir"\n'
                '[source]\npath = "./no-existe.jpg"\n'
                '[display]\nmode = "image"\n'
                '[daemon]\ncontrol_user = ""\n',
                encoding="utf-8",
            )
            imagen = Path(tmp) / "panel.gif"
            imagen.write_bytes(b"GIF89a")
            args = argparse.Namespace(config=str(config_path), user="tester",
                                      source=str(imagen))
            self.assertEqual(cli.cmd_init(args), 0)
            config = config_mod.load_config(config_path)
            self.assertEqual(config["daemon"]["control_user"], "tester")
            self.assertEqual(config["source"]["path"], "./panel.gif")
            self.assertEqual(config["display"]["mode"], "gif")

    def test_init_repara_una_ruta_rota(self):
        """Si el TOML se mueve a otra carpeta, init encuentra la imagen."""
        import argparse

        from lcdtuf import cli

        with tempfile.TemporaryDirectory() as tmp:
            config_dir = Path(tmp) / "config"
            config_dir.mkdir()
            config_path = config_dir / "config.toml"
            config_path.write_text(
                'basedir = "config_dir"\n'
                '[source]\npath = "./no-existe.gif"\n'
                '[display]\nmode = "gif"\n'
                '[daemon]\ncontrol_user = ""\n',
                encoding="utf-8",
            )
            args = argparse.Namespace(config=str(config_path), user=None,
                                      source=None)
            self.assertEqual(cli.cmd_init(args), 0)
            config = config_mod.load_config(config_path)
            final = config_mod.resolve_source_path(config, config_path)
            self.assertTrue(final.exists(), f"{final} deberia existir")
            self.assertIn(final.name, cli.DEFAULT_SOURCE_CANDIDATES)

    def test_init_no_pisa_lo_ya_puesto(self):
        import argparse

        from lcdtuf import cli

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                '[source]\npath = "./mio.gif"\n'
                '[display]\nmode = "gif"\n'
                '[daemon]\ncontrol_user = "otro"\n',
                encoding="utf-8",
            )
            imagen = Path(tmp) / "mio.gif"
            imagen.write_bytes(b"GIF89a")
            args = argparse.Namespace(config=str(config_path), user="tester",
                                      source=None)
            self.assertEqual(cli.cmd_init(args), 0)
            config = config_mod.load_config(config_path)
            self.assertEqual(config["daemon"]["control_user"], "otro")
            self.assertEqual(config["source"]["path"], "./mio.gif")


class TestInstalador(unittest.TestCase):
    """El servicio no puede ejecutar codigo del home del usuario (S1)."""

    def _render(self, plantilla, valores, tmp):
        """Renderiza una plantilla con scripts/render-template.py."""
        import subprocess

        destino = Path(tmp) / "renderizado.txt"
        subprocess.run(
            [sys.executable, str(REPO / "scripts/render-template.py"),
             str(plantilla), str(destino)]
            + [f"{clave}={valor}" for clave, valor in valores.items()],
            check=True,
        )
        return destino.read_text(encoding="utf-8")

    def _dry_run(self, tmp):
        """Ejecuta install.sh --dry-run sin tocar el sistema."""
        import os
        import subprocess

        libdir = Path(tmp) / "lib" / "lcd-tuf"
        unit = Path(tmp) / "systemd" / "lcd-tuf.service"
        config = Path(tmp) / "config.toml"
        entorno = dict(os.environ)
        entorno.update({
            "LCD_TUF_LIBDIR": str(libdir),
            "LCD_TUF_UNIT": str(unit),
            "LCD_TUF_CONFIG": str(config),
        })
        proc = subprocess.run(
            ["bash", str(REPO / "scripts/install.sh"), "--dry-run"],
            capture_output=True, text=True, env=entorno, timeout=120,
        )
        return proc, libdir, unit, config

    def test_la_unidad_apunta_al_codigo_instalado(self):
        with tempfile.TemporaryDirectory() as tmp:
            libdir = Path(tmp) / "usr" / "lib" / "lcd-tuf"
            config = Path(tmp) / "home" / "usuario" / "config.toml"
            texto = self._render(
                REPO / "systemd/lcd-tuf.service",
                {"LIBDIR": str(libdir), "CONFIG": str(config),
                 "PYTHON": sys.executable},
                tmp,
            )
        # El codigo sale de la ruta de root.
        # Sin comillas: systemd no las quita ahi.
        self.assertIn(f"WorkingDirectory={libdir}", texto)
        self.assertIn(f'PYTHONPATH={libdir}', texto)
        # Y la configuracion sigue en el home del usuario.
        self.assertIn(f'--config "{config}"', texto)
        # El checkout del usuario no aparece por ningun lado.
        self.assertNotIn(str(REPO), texto)
        # No queda ningun marcador sin sustituir.
        self.assertNotIn("__LIBDIR__", texto)
        self.assertNotIn("__CONFIG__", texto)
        self.assertNotIn("__PYTHON__", texto)

    def test_las_rutas_con_ampersand_y_pipe_sobreviven(self):
        """Regresion: con sed, & rompia la unidad y | rompia el comando."""
        with tempfile.TemporaryDirectory() as tmp:
            texto = self._render(
                REPO / "systemd/lcd-tuf.service",
                {"LIBDIR": "/srv/dir&con|amp",
                 "CONFIG": "/home/usu&rio/config.toml",
                 "PYTHON": "/usr/bin/python3"},
                tmp,
            )
        self.assertIn("/srv/dir&con|amp", texto)
        self.assertIn("/home/usu&rio/config.toml", texto)
        self.assertNotIn("__LIBDIR__", texto)
        self.assertNotIn("__CONFIG__", texto)

    def test_la_unidad_declara_el_endurecimiento(self):
        unit = (REPO / "systemd/lcd-tuf.service").read_text(encoding="utf-8")
        for directiva in ("NoNewPrivileges=true", "PrivateTmp=true",
                          "ProtectSystem=full",
                          "RestrictAddressFamilies=AF_UNIX",
                          "ReadWritePaths=/run/lcd-tuf"):
            self.assertIn(directiva, unit)
        directivas = [linea.strip() for linea in unit.splitlines()]
        # ProtectHome bloquearia el config.toml del usuario (lo escribe el
        # comando apply) y DevicePolicy=closed dejaria al daemon sin
        # /dev/hidraw*: no se usan a proposito.
        self.assertFalse([d for d in directivas if d.startswith("ProtectHome")])
        self.assertFalse([d for d in directivas if d.startswith("DevicePolicy")])
        # Pero el comentario explica las dos ausencias.
        self.assertIn("ProtectHome", unit)
        self.assertIn("DevicePolicy=closed", unit)

    def test_en_modo_raw_no_se_envia_un_fichero_que_no_es_jpeg(self):
        from lcdtuf import engine as engine_mod

        with tempfile.TemporaryDirectory() as tmp:
            origen = Path(tmp) / "no-es-jpeg.png"
            origen.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 100)
            config = config_mod.default_config()
            config["display"]["mode"] = "image"
            config["display"]["raw"] = True
            config["source"]["path"] = str(origen)
            motor = engine_mod.DisplayEngine(config, None, None)
            self.addCleanup(motor.close)
            motor.prepare()
            self.assertIsNotNone(motor.content_error)
            self.assertIn("JPEG", motor.content_error)

    def test_un_toml_invalido_no_revienta_la_cli(self):
        from lcdtuf import cli

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text("esto no es toml [[[", encoding="utf-8")
            codigo = cli.main(["--config", str(config_path), "status"])
            self.assertEqual(codigo, 2)

    def test_la_unidad_renderizada_es_valida_para_systemd(self):
        """Lo que systemd no acepta (comillas en WorkingDirectory, una
        seccion [Install] que se pierde) rompe el servicio entero."""
        import shutil
        import subprocess

        if not shutil.which("systemd-analyze"):
            self.skipTest("systemd-analyze no disponible")
        with tempfile.TemporaryDirectory() as tmp:
            # El nombre tiene que ser el de la unidad: systemd lo deduce
            # del nombre del fichero.
            destino = Path(tmp) / "lcd-tuf.service"
            subprocess.run(
                [sys.executable, str(REPO / "scripts/render-template.py"),
                 str(REPO / "systemd/lcd-tuf.service"), str(destino),
                 "LIBDIR=/usr/lib/lcd-tuf", "PYTHON=/usr/bin/python3",
                 "CONFIG=/home/usuario/config.toml"],
                check=True,
            )
            proc = subprocess.run(
                ["systemd-analyze", "verify", str(destino)],
                capture_output=True, text=True, timeout=60,
            )
            salida = proc.stdout + proc.stderr
            self.assertNotIn("bad unit file setting", salida)
            self.assertNotIn("fatal error", salida)

    def test_la_unidad_en_modo_usuario_lleva_usuario_y_grupo(self):
        """Sin root: el servicio corre como el usuario y con el grupo."""
        with tempfile.TemporaryDirectory() as tmp:
            unidad = self._render(
                REPO / "systemd" / "lcd-tuf.service",
                {"LIBDIR": "/usr/lib/lcd-tuf", "PYTHON": "/usr/bin/python3",
                 "CONFIG": "/home/usuario/config.toml",
                 "USER_DIRECTIVES": "User=luis\nSupplementaryGroups=lcd-tuf",
                 "RUNTIME_DIR_MODE": "0700"},
                tmp,
            )
            self.assertIn("User=luis", unidad)
            self.assertIn("SupplementaryGroups=lcd-tuf", unidad)
            self.assertIn("RuntimeDirectoryMode=0700", unidad)
            # La linea no puede estar comentada: asi el servicio seguia
            # corriendo como root sin que se notase.
            lineas = [linea.strip() for linea in unidad.splitlines()]
            self.assertIn("User=luis", lineas)

    def test_la_unidad_en_modo_root_no_lleva_usuario(self):
        """El modo root es el escape hatch: la unidad va sin User=."""
        with tempfile.TemporaryDirectory() as tmp:
            unidad = self._render(
                REPO / "systemd" / "lcd-tuf.service",
                {"LIBDIR": "/usr/lib/lcd-tuf", "PYTHON": "/usr/bin/python3",
                 "CONFIG": "/home/usuario/config.toml",
                 "USER_DIRECTIVES": "", "RUNTIME_DIR_MODE": "0755"},
                tmp,
            )
            self.assertNotIn("User=", unidad)
            self.assertNotIn("SupplementaryGroups=", unidad)
            self.assertIn("RuntimeDirectoryMode=0755", unidad)
            lineas = [linea.strip() for linea in unidad.splitlines()]
            self.assertFalse([linea for linea in lineas
                              if linea.startswith("User=")])

    def test_el_instalador_prepara_el_grupo_y_la_regla_udev(self):
        instalador = (REPO / "scripts" / "install.sh").read_text(
            encoding="utf-8")
        # El grupo se crea con sysusers (idempotente) y la regla da el
        # dispositivo a ese grupo, no solo a la sesion activa.
        self.assertIn("lcd-tuf", instalador)
        self.assertIn("sysusers.d", instalador)
        self.assertIn('MODE="0660"', instalador)
        self.assertIn('GROUP="%s"', instalador)

    def test_el_rebind_avisa_que_necesita_root(self):
        import os

        from lcdtuf import cli

        codigo = cli.main(["rebind"])
        if os.geteuid() == 0:
            self.assertEqual(codigo, 0)
        else:
            self.assertEqual(codigo, 1)

    def test_el_helper_de_reanudar_usa_el_codigo_instalado(self):
        helper = (REPO / "scripts" / "system-sleep-rebind.sh").read_text(
            encoding="utf-8")
        self.assertIn("__LIBDIR__", helper)
        self.assertIn("-m lcdtuf rebind", helper)

    def test_la_unidad_se_puede_habilitar_en_el_arranque(self):
        """Sin [Install], el servicio no arranca solo tras el arranque."""
        unidad = (REPO / "systemd" / "lcd-tuf.service").read_text(
            encoding="utf-8")
        self.assertIn("[Install]", unidad)
        self.assertIn("WantedBy=multi-user.target", unidad)

    def test_el_instalador_no_ejecuta_codigo_del_repo_como_root(self):
        """El repositorio es del usuario: root no debe ejecutar su codigo."""
        instalador = (REPO / "scripts" / "install.sh").read_text(
            encoding="utf-8")
        # Ninguna llamada directa al renderizador fuera del dry-run.
        self.assertNotIn('"$PYTHON_BIN" "$REPO/scripts/render-template.py" \\',
                          instalador.replace("\\\n", " "))
        # El renderizado y el init van como el usuario.
        self.assertIn("render_plantilla_como_usuario", instalador)
        self.assertIn("run_as_user", instalador)

    def test_apply_rechaza_secciones_que_no_son_tablas(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[display]\nmode = "image"\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            respuesta = daemon._apply({"daemon": "x"})
            self.assertFalse(respuesta["ok"])
            self.assertIn("no es una tabla", respuesta["error"])
            # El TOML en disco sigue siendo valido.
            config_mod.load_config(config_path)

    def test_el_respaldo_toml_no_sale_con_caracteres_de_control(self):
        import tomllib

        texto = config_mod.dumps_toml({"logging": {"level": "a\x07b\x1bc"}})
        datos = tomllib.loads(texto)
        self.assertEqual(datos["logging"]["level"], "a\x07b\x1bc")

    def test_el_control_user_no_se_cambia_desde_el_socket(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[daemon]\ncontrol_user = "alguien"\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)
            daemon = daemon_mod.LcdDaemon(
                config, config_path,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            respuesta = daemon._apply({"daemon": {"control_user": "root"}})
            self.assertFalse(respuesta["ok"])
            self.assertIn("despliegue", respuesta["error"])

    def test_el_instalador_comprueba_que_el_servicio_queda_activo(self):
        """Si no, la instalacion dice "Listo" con el daemon caido."""
        instalador = (REPO / "scripts" / "install.sh").read_text(
            encoding="utf-8")
        self.assertIn("systemctl is-active", instalador)
        self.assertIn("journalctl -u lcd-tuf.service", instalador)

    def test_el_desinstalador_borra_el_grupo_del_dispositivo(self):
        """Si no, queda un grupo del sistema sin nada que lo use."""
        uninstall = (REPO / "scripts" / "uninstall.sh").read_text(
            encoding="utf-8")
        self.assertIn("groupdel", uninstall)
        self.assertIn("lcd-tuf", uninstall)
        self.assertIn("sysusers.d", uninstall)

    def test_el_desinstalador_borra_el_codigo_instalado(self):
        """Si no, desinstalar deja codigo de root en el sistema."""
        uninstall = (REPO / "scripts" / "uninstall.sh").read_text(
            encoding="utf-8")
        self.assertIn("LCD_TUF_LIBDIR", uninstall)
        self.assertIn('rm -rf "$LIBDIR"', uninstall)

    def test_el_dry_run_no_escribe_nada(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc, libdir, unit, config = self._dry_run(tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertFalse(libdir.exists(),
                             "el dry-run no puede crear el directorio de codigo")
            self.assertFalse(unit.exists(),
                             "el dry-run no puede crear la unidad")
            self.assertFalse(config.exists(),
                             "el dry-run no puede tocar la configuracion")
            salida = proc.stdout
        self.assertIn(str(libdir), salida)
        self.assertIn(str(config), salida)
        self.assertNotIn("__LIBDIR__", salida)
        self.assertNotIn("__CONFIG__", salida)

    def test_el_comando_lanzado_usa_el_codigo_instalado(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc, libdir, unit, config = self._dry_run(tmp)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            salida = proc.stdout
        self.assertIn(f'PYTHONPATH="{libdir}"', salida)
        self.assertIn(f'--config "{config}"', salida)
        # El comando no puede arrancar el codigo del checkout.
        self.assertNotIn(f'PYTHONPATH="{REPO}"', salida)


class TestDashboardUnits(unittest.TestCase):
    def test_celsius_and_fahrenheit(self):
        self.assertEqual(dashboard._fmt_temp(45), "45\u00b0C")
        self.assertEqual(dashboard._fmt_temp(45, "fahrenheit"), "113\u00b0F")
        self.assertEqual(dashboard._fmt_temp(None), "--\u00b0")
        self.assertEqual(dashboard._fmt_temp_short(45, "fahrenheit"), "113\u00b0")

    def test_clock_format(self):
        from lcdtuf import sensors

        self.assertRegex(sensors.read_clock("24h"), r"^\d{2}:\d{2}:\d{2}$")
        self.assertRegex(sensors.read_clock("12h"), r"^\d{2}:\d{2}:\d{2} (AM|PM)$")

    def test_el_reloj_no_depende_del_locale(self):
        """Con GTK inicializado el locale cambia y %p sale vacio."""
        import locale

        from lcdtuf import sensors

        try:
            from lcdtuf import gui
        except Exception:  # pragma: no cover - depende del entorno
            self.skipTest("gi no disponible")
        with tempfile.TemporaryDirectory() as tmp:
            gui.LcdApplication(Path(tmp) / "config.toml")
        locale.setlocale(locale.LC_ALL, "es_CL.UTF-8")
        self.assertRegex(sensors.read_clock("12h"), r"^\d{2}:\d{2}:\d{2} (AM|PM)$")


class TestSizeLimit(unittest.TestCase):
    """El JPEG siempre tiene que caber en los 39 chunks del LCD."""

    def test_converted_images_fit(self):
        from lcdtuf.protocol import MAX_CHUNKS, PAYLOAD_LEN

        limite = MAX_CHUNKS * PAYLOAD_LEN
        candidatas = [
            REPO / "screen.jpg",
            Path.home() / "Descargas/1273320.jpg",
            Path.home() / "Imágenes/wallhaven-4vk663.png",
        ]
        for ruta in candidatas:
            if not ruta.exists():
                continue
            with tempfile.TemporaryDirectory() as tmp:
                out = Path(tmp) / "o.jpg"
                imaging.convert_image(ruta, out)
                self.assertLessEqual(
                    out.stat().st_size, limite,
                    f"{ruta.name} no cabe en el LCD")


class TestLayout(unittest.TestCase):
    """El texto no puede salirse de los 320 px de la pantalla."""

    def _text_width(self, text, font):
        from PIL import Image, ImageDraw

        draw = ImageDraw.Draw(Image.new("RGB", (320, 320)))
        box = draw.textbbox((0, 0), text, font=font)
        return box[2] - box[0]

    def test_card_chips_fit_in_their_cell(self):
        fonts = dashboard._fonts()
        valores = ["104\u00b0C", "--\u00b0C", "100%", "--%", "113\u00b0F"]
        for valor in valores:
            ancho = self._text_width(valor, fonts["chip_value"])
            self.assertLessEqual(
                ancho, 150,
                f"el valor {valor!r} ({ancho}px) no cabe en su celda")

    def test_overlay_text_fits_the_bar(self):
        from PIL import Image, ImageDraw

        draw = ImageDraw.Draw(Image.new("RGB", (320, 320)))
        casos = [
            "CPU 46\u00b0   GPU 40\u00b0   NVMe 31\u00b0   LOAD 38%",
            "CPU 104\u00b0   GPU 88\u00b0   NVMe 104\u00b0   LOAD 100%",
            "CPU --\u00b0   GPU --\u00b0   NVMe --\u00b0   LOAD 0%",
        ]
        for texto in casos:
            tam = 18
            while tam > 11:
                fuente = dashboard._font_at(tam, bold=False)
                if self._text_width(texto, fuente) <= 320 - 24:
                    break
                tam -= 1
            ancho = self._text_width(texto, fuente)
            self.assertLessEqual(
                ancho, 320 - 24,
                f"el texto {texto!r} ({ancho}px) no cabe en la barra")


class TestUsbRebind(unittest.TestCase):
    def test_rebind_is_callable(self):
        from lcdtuf import protocol

        self.assertTrue(callable(protocol.rebind_usbhid))

    def test_rebind_without_root_is_noop(self):
        import os

        from lcdtuf import protocol

        if os.geteuid() == 0:
            self.skipTest("corre como root")
        self.assertEqual(protocol.rebind_usbhid(), [])


class TestImaging(unittest.TestCase):
    def test_convert_image(self):
        source = REPO / "screen.jpg"
        if not source.exists():
            self.skipTest("no hay screen.jpg")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out.jpg"
            imaging.convert_image(source, out)
            self.assertTrue(out.exists())
            self.assertGreater(out.stat().st_size, 0)
            from PIL import Image

            with Image.open(out) as im:
                self.assertEqual(im.size, (320, 320))
            imaging.check_jpeg_size(out.read_bytes())

    def test_gif_frames(self):
        source = REPO / "cyber-punk.gif"
        if not source.exists():
            self.skipTest("no hay cyber-punk.gif")
        with tempfile.TemporaryDirectory() as tmp:
            frames = imaging.extract_gif_frames(source, Path(tmp))
            self.assertGreater(len(frames), 0)
            for path, delay in frames:
                self.assertTrue(path.exists())
                self.assertGreaterEqual(delay, imaging.MIN_FRAME_DELAY)
                self.assertLessEqual(delay, imaging.MAX_FRAME_DELAY)

    def test_gif_frames_drops_stale_frames(self):
        """Al extraer otro GIF mas corto no deben quedar cuadros viejos.

        Si sobran, los delays no cuadran con el numero de cuadros y el GIF
        se reproduce a 2 s por cuadro (el maximo) en vez de al ritmo real.
        """
        import subprocess

        if not imaging.ffmpeg_available():
            self.skipTest("no hay ffmpeg")
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            largos, cortos = tmp / "largo.gif", tmp / "corto.gif"
            for destino, numero in ((largos, 12), (cortos, 4)):
                cuadros = tmp / f"c_{numero}"
                cuadros.mkdir()
                for indice in range(numero):
                    Image.new("RGB", (320, 320),
                              (indice * 20 % 256, 40, 90)).save(
                                  cuadros / f"{indice:04d}.png")
                subprocess.run(
                    [
                        imaging.FFMPEG, "-y", "-v", "error", "-framerate", "12",
                        "-i", str(cuadros / "%04d.png"),
                        "-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                        "-loop", "0", str(destino),
                    ],
                    check=True,
                )

            destino = tmp / "cuadros"
            destino.mkdir()
            imaging.extract_gif_frames(largos, destino, 0)
            frames = imaging.extract_gif_frames(cortos, destino, 0)
            self.assertEqual(len(frames), 4)
            for _, delay in frames:
                self.assertLess(delay, imaging.MAX_FRAME_DELAY)


class TestGifCheck(unittest.TestCase):
    """Verificacion de GIFs para el panel (lcdtuf.gifcheck)."""

    def _encode_gif(self, tmp: Path, imagenes, fps: int = 12) -> Path:
        """Codifica un GIF igual que lo hace scripts/build-gamer-gif.sh."""
        import subprocess

        if not imaging.ffmpeg_available():
            self.skipTest("no hay ffmpeg")
        cuadros = Path(tmp) / "cuadros"
        cuadros.mkdir()
        for indice, imagen in enumerate(imagenes):
            imagen.save(cuadros / f"{indice:04d}.png")
        gif = Path(tmp) / "prueba.gif"
        subprocess.run(
            [
                imaging.FFMPEG, "-y", "-v", "error", "-framerate", str(fps),
                "-i", str(cuadros / "%04d.png"),
                "-vf", "split[s0][s1];[s0]palettegen[p];[s1][p]paletteuse",
                "-loop", "0", str(gif),
            ],
            check=True,
        )
        return gif

    def test_check_gif_ok(self):
        from PIL import Image

        from lcdtuf.gifcheck import check_gif

        with tempfile.TemporaryDirectory() as tmp:
            gif = self._encode_gif(
                Path(tmp),
                [Image.new("RGB", (320, 320), (i * 20 % 256, 40, 90))
                 for i in range(12)],
            )
            info = check_gif(gif)
            self.assertEqual(info["cuadros"], 12)
            self.assertLessEqual(info["jpeg_max"], info["limite"])
            self.assertGreater(info["margen"], 0)
            self.assertGreaterEqual(info["delay_min"], imaging.MIN_FRAME_DELAY)
            self.assertLessEqual(info["delay_max"], imaging.MAX_FRAME_DELAY)

    def test_check_gif_fails_when_frame_is_too_big(self):
        import random

        from PIL import Image

        from lcdtuf.gifcheck import GifError, check_gif

        aleatorio = random.Random(7)
        ruido = Image.new("RGB", (320, 320))
        ruido.putdata([
            (aleatorio.randrange(256), aleatorio.randrange(256),
             aleatorio.randrange(256))
            for _ in range(320 * 320)
        ])
        with tempfile.TemporaryDirectory() as tmp:
            gif = self._encode_gif(Path(tmp), [ruido])
            with self.assertRaises(GifError):
                check_gif(gif)

    def test_check_gif_missing_file(self):
        from lcdtuf.gifcheck import GifError, check_gif

        with self.assertRaises(GifError):
            check_gif(Path("/nonexistent/nao-existe.gif"))


class TestDashboard(unittest.TestCase):
    def test_card_size(self):
        image = dashboard.render_temps_card()
        self.assertEqual(image.size, (320, 320))

    def test_overlay(self):
        from PIL import Image

        base = Image.new("RGB", (640, 480), (20, 20, 20))
        result = dashboard.overlay_temps(base)
        self.assertEqual(result.size, (320, 320))


if __name__ == "__main__":
    unittest.main()


class TestDiffConfig(unittest.TestCase):
    def test_solo_devuelve_las_claves_cambiadas(self):
        viejo = {"display": {"mode": "image", "brightness": 100},
                 "source": {"path": "./a.jpg"}}
        nuevo = {"display": {"mode": "gif", "brightness": 100},
                 "source": {"path": "./a.jpg"}}
        self.assertEqual(config_mod.diff_config(viejo, nuevo),
                         {"display": {"mode": "gif"}})

    def test_una_clave_nueva_sigue_siendo_un_cambio(self):
        viejo = {"display": {"mode": "image"}}
        nuevo = {"display": {"mode": "image", "raw": True}}
        self.assertEqual(config_mod.diff_config(viejo, nuevo),
                         {"display": {"raw": True}})

    def test_sin_cambios_no_devuelve_nada(self):
        config = config_mod.default_config()
        self.assertEqual(config_mod.diff_config(config, dict(config)), {})


class TestPreviewImagen(unittest.TestCase):
    def test_en_modo_imagen_se_escribe_la_vista_previa(self):
        from lcdtuf import engine as engine_mod
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            origen = Path(tmp) / "panel.jpg"
            Image.new("RGB", (320, 320), (10, 20, 30)).save(origen)
            preview = Path(tmp) / "preview.png"
            config = config_mod.default_config()
            config["display"]["mode"] = "image"
            config["source"]["path"] = str(origen)
            motor = engine_mod.DisplayEngine(config, None, preview)
            self.addCleanup(motor.close)
            motor.prepare()
            self.assertIsNone(motor.content_error)
            self.assertTrue(preview.exists(), "la vista previa debe escribirse")

    def test_la_vista_previa_no_es_legible_por_otros(self):
        """Sin root el daemon es el usuario de la GUI: 0600 alcanza."""
        import os
        import stat as stat_mod

        from lcdtuf import engine as engine_mod
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            preview = Path(tmp) / "preview.png"
            motor = engine_mod.DisplayEngine(config_mod.default_config(), None,
                                            preview)
            self.addCleanup(motor.close)
            imagen = Path(tmp) / "panel.png"
            Image.new("RGB", (320, 320)).save(imagen)
            motor._write_preview(imagen)
            modo = stat_mod.S_IMODE(os.stat(preview).st_mode)
            esperado = 0o644 if os.geteuid() == 0 else 0o600
            self.assertEqual(modo, esperado)

    def test_el_error_de_la_vista_previa_no_se_traga(self):
        from lcdtuf import engine as engine_mod

        with tempfile.TemporaryDirectory() as tmp:
            preview = Path(tmp) / "preview.png"
            motor = engine_mod.DisplayEngine(config_mod.default_config(), None,
                                            preview)
            self.addCleanup(motor.close)
            motor._write_preview(Path(tmp) / "no-existe.png")
            self.assertIsNotNone(motor.content_error)


class TestAckGif(unittest.TestCase):
    def test_el_ack_se_pide_en_el_primer_cuadro(self):
        from lcdtuf import engine as engine_mod

        class SesionFalsa:
            is_open = True

            def __init__(self):
                self.timeouts = []

            def send_init(self, brightness=100):
                return None

            def close(self):
                return None

            def send(self, packets, send_init=True, ack_timeout=2.0,
                     brightness=100):
                self.timeouts.append(ack_timeout)
                return True

        with tempfile.TemporaryDirectory() as tmp:
            config = config_mod.default_config()
            config["display"]["mode"] = "gif"
            motor = engine_mod.DisplayEngine(config, None, None)
            self.addCleanup(motor.close)
            sesion = SesionFalsa()
            motor.session = sesion
            motor._frames = [([b"a"], 0.0), ([b"b"], 0.0), ([b"c"], 0.0)]
            motor.send_cycle()
            self.assertEqual(sesion.timeouts[0], motor.ack_timeout)
            self.assertEqual(sesion.timeouts[1:], [0.0, 0.0])
            self.assertTrue(motor.last_ack)
            self.assertEqual(motor.frames_sent, 3)

    def test_un_cuadro_sin_ack_no_pisa_el_ultimo_ack(self):
        from lcdtuf import engine as engine_mod

        with tempfile.TemporaryDirectory() as tmp:
            motor = engine_mod.DisplayEngine(config_mod.default_config(), None,
                                            None)
            self.addCleanup(motor.close)
            motor.last_ack = True
            motor._record(False, con_ack=False)
            self.assertTrue(motor.last_ack)
            self.assertEqual(motor.frames_sent, 1)


class TestCalidadYDelays(unittest.TestCase):
    def _ruido(self, path):
        import os

        from PIL import Image

        # Ruido suavizado: no cabe con la calidad por defecto, pero si
        # con una calidad mas baja (asi hay algo que cachear).
        imagen = Image.frombytes("RGB", (320, 320), os.urandom(320 * 320 * 3))
        imagen = imagen.resize((240, 240), Image.LANCZOS)
        imagen = imagen.resize((320, 320), Image.LANCZOS)
        imagen.save(path)

    def test_el_cache_de_calidad_se_une_entre_cuadros(self):
        import lcdtuf.imaging as imaging

        with tempfile.TemporaryDirectory() as tmp:
            origen = Path(tmp) / "ruido.png"
            self._ruido(origen)
            imaging._QUALITY_CACHE.clear()
            llamadas = []
            real = imaging.subprocess.run

            def contando(cmd, *args, **kwargs):
                llamadas.append(cmd)
                return real(cmd, *args, **kwargs)

            imaging.subprocess.run = contando
            try:
                imaging.convert_image(origen, Path(tmp) / "a.jpg", 0,
                                      quality_key="gif")
                primera = len(llamadas)
                llamadas.clear()
                imaging.convert_image(origen, Path(tmp) / "b.jpg", 0,
                                      quality_key="gif")
                segunda = len(llamadas)
            finally:
                imaging.subprocess.run = real
            self.assertGreater(primera, 1,
                               "esta imagen deberia necesitar bajar calidad")
            self.assertEqual(segunda, 1,
                             "con la cache, un solo intento deberia bastar")

    def test_los_pts_ilegibles_no_desalinean_los_delays(self):
        import lcdtuf.imaging as imaging

        class Resultado:
            stdout = "0.000000\nN/A\n1.000000\n"

        real = imaging.subprocess.run

        def falso(cmd, *args, **kwargs):
            if cmd[0] == imaging.FFPROBE:
                return Resultado()
            return real(cmd, *args, **kwargs)

        imaging.subprocess.run = falso
        try:
            pts = imaging.frame_timestamps(Path("x.gif"))
            delays = imaging.frame_delays(Path("x.gif"))
        finally:
            imaging.subprocess.run = real
        self.assertEqual(pts, [0.0, None, 1.0])
        self.assertEqual(len(delays), len(pts))
        self.assertTrue(all(d is not None for d in delays))


class TestClienteNoBloqueante(unittest.TestCase):
    """El cliente se puede usar fuera del hilo principal (S14)."""

    def test_la_ruta_del_socket_sale_de_la_configuracion(self):
        from lcdtuf import client as client_mod

        self.assertEqual(
            client_mod.socket_path_from_config(
                {"daemon": {"socket_path": "/run/otro.sock"}}),
            "/run/otro.sock")
        self.assertEqual(client_mod.socket_path_from_config({}),
                         client_mod.DEFAULT_SOCKET_PATH)
        self.assertEqual(client_mod.socket_path_from_config(
            {"daemon": {"socket_path": ""}}),
            client_mod.DEFAULT_SOCKET_PATH)

    def test_el_cliente_se_recrea_si_cambia_el_socket(self):
        from lcdtuf import client as client_mod

        config = {"daemon": {"socket_path": "/run/a.sock"}}
        primero = client_mod.client_for(config)
        # Misma ruta: se reutiliza el cliente.
        segundo = client_mod.client_for(config, primero)
        self.assertIs(segundo, primero)
        # Ruta nueva: hace falta un cliente nuevo.
        otro = client_mod.client_for(
            {"daemon": {"socket_path": "/run/b.sock"}}, primero)
        self.assertIsNot(otro, primero)
        self.assertEqual(otro.socket_path, "/run/b.sock")

    def test_el_timeout_del_poll_es_corto(self):
        from lcdtuf import client as client_mod

        self.assertLessEqual(client_mod.STATUS_TIMEOUT, 3.0)
        self.assertLess(client_mod.STATUS_TIMEOUT, 30.0)
        self.assertGreater(client_mod.APPLY_TIMEOUT,
                           client_mod.STATUS_TIMEOUT)

    def test_una_respuesta_con_error_no_es_daemon_en_linea(self):
        from lcdtuf import client as client_mod

        self.assertTrue(client_mod.response_ok({"ok": True}))
        self.assertFalse(client_mod.response_ok({"ok": False, "error": "boom"}))
        self.assertFalse(client_mod.response_ok({}))
        self.assertFalse(client_mod.response_ok(None))

    def test_la_peticion_se_hace_en_otro_hilo(self):
        import threading

        from lcdtuf import client as client_mod

        class ClienteLento:
            def __init__(self):
                self.empezado = threading.Event()
                self.liberar = threading.Event()
                self.terminado = threading.Event()
                self.hilo = None
                self.timeout = None
                self.payload = None

            def request(self, payload, timeout=None):
                self.hilo = threading.get_ident()
                self.timeout = timeout
                self.payload = payload
                self.empezado.set()
                self.liberar.wait(5.0)
                self.terminado.set()
                return {"ok": True, "status": {"state": "enviando"}}

        cliente = ClienteLento()
        recibidas = []
        hilo = client_mod.run_in_background(
            cliente, {"cmd": "status"}, recibidas.append, timeout=2.0)
        self.assertTrue(cliente.empezado.wait(2.0))
        # La llamada no espera: el hilo principal sigue libre.
        self.assertFalse(cliente.terminado.is_set())
        self.assertNotEqual(cliente.hilo, threading.get_ident())
        self.assertEqual(cliente.timeout, 2.0)
        self.assertEqual(cliente.payload, {"cmd": "status"})
        cliente.liberar.set()
        hilo.join(5.0)
        self.assertFalse(hilo.is_alive())
        self.assertEqual(recibidas, [{"ok": True, "status": {"state": "enviando"}}])

    def test_un_daemon_caido_entrega_none(self):
        from lcdtuf import client as client_mod

        class ClienteCaido:
            def request(self, payload, timeout=None):
                raise client_mod.DaemonUnavailable("no esta escuchando")

        recibidas = []
        hilo = client_mod.run_in_background(ClienteCaido(), {}, recibidas.append)
        hilo.join(5.0)
        self.assertEqual(recibidas, [None])


class TestRutaPortableYDashboard(unittest.TestCase):
    """La GUI guarda rutas portables y expone el reloj y las unidades."""

    def setUp(self):
        try:
            from lcdtuf import gui
        except Exception as exc:  # pragma: no cover - depende del entorno
            self.skipTest(f"gi no disponible: {exc}")
        self.gui = gui

    def test_una_ruta_dentro_del_toml_se_guarda_relativa(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(
                config_mod.portable_path(base / "gamer.gif", base),
                "./gamer.gif")
            # Una ruta de fuera no se puede relativa: se deja absoluta.
            self.assertTrue(
                config_mod.portable_path("/otro/gamer.gif", base)
                .startswith("/otro/"))

    def test_el_selector_guarda_una_ruta_portable(self):
        class Fichero:
            def __init__(self, path):
                self._path = path

            def get_path(self):
                return self._path

        class Dialogo:
            def __init__(self, path):
                self._fichero = Fichero(path)

            def get_file(self):
                return self._fichero

            def destroy(self):
                pass

        class Fila:
            def __init__(self, selected=0):
                self._selected = selected

            def get_selected(self):
                return self._selected

            def set_selected(self, value):
                self._selected = value

            def set_subtitle(self, value):
                self.subtitle = value

        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text('[source]\npath = "./gamer.gif"\n',
                                   encoding="utf-8")
            config = config_mod.load_config(config_path)

            class Ventana:
                pass

            ventana = Ventana()
            ventana.config = config
            ventana.config_path = config_path
            ventana.image_row = Fila()
            ventana.mode_row = Fila(0)
            ventana.rotate_row = Fila(0)
            ventana.interval_spin = type("Spin", (), {
                "get_value": lambda self: 2.0})()
            ventana.overlay_switch = type("Switch", (), {
                "get_active": lambda self: False})()
            ventana.brightness_scale = type("Scale", (), {
                "get_value": lambda self: 100.0})()
            ventana._update_mode_visibility = lambda: None
            ventana._render_local_preview = lambda: None

            from gi.repository import Gtk

            self.gui.LcdWindow._on_file_chosen(
                ventana, Dialogo(str(Path(tmp) / "nuevo.gif")),
                Gtk.ResponseType.ACCEPT)
            self.assertEqual(config["source"]["path"], "./nuevo.gif")

    def test_el_payload_lleva_el_reloj_y_las_unidades(self):
        class Fila:
            def __init__(self, selected=0):
                self._selected = selected

            def get_selected(self):
                return self._selected

            def set_selected(self, value):
                self._selected = value

        class Ventana:
            pass

        ventana = Ventana()
        ventana.config = config_mod.default_config()
        ventana.mode_row = Fila(0)
        ventana.rotate_row = Fila(0)
        ventana.interval_spin = type("Spin", (), {
            "get_value": lambda self: 2.0})()
        ventana.overlay_switch = type("Switch", (), {
            "get_active": lambda self: False})()
        ventana.brightness_scale = type("Scale", (), {
            "get_value": lambda self: 100.0})()
        ventana.clock_row = Fila(1)
        ventana.unit_row = Fila(1)

        payload = self.gui.LcdWindow._build_payload(ventana)
        self.assertEqual(payload["dashboard"]["time_format"], "12h")
        self.assertEqual(payload["dashboard"]["temperature_unit"], "fahrenheit")


class TestArranqueDeLaGui(unittest.TestCase):
    """La GUI tiene que poder arrancar."""

    def test_la_aplicacion_se_puede_crear(self):
        """Adw.Application no tiene set_icon_name: la GUI no abria."""
        try:
            from lcdtuf import gui
        except Exception as exc:  # pragma: no cover - depende del entorno
            self.skipTest(f"gi no disponible: {exc}")
        with tempfile.TemporaryDirectory() as tmp:
            app = gui.LcdApplication(Path(tmp) / "config.toml")
            self.assertIsNotNone(app)


class TestGuiSinBloqueo(unittest.TestCase):
    """La GUI no bloquea el hilo de GTK (S14, D6, D7)."""

    def setUp(self):
        try:
            from lcdtuf import gui
        except Exception as exc:  # pragma: no cover - depende del entorno
            self.skipTest(f"gi no disponible: {exc}")
        self.gui = gui

    # ------------------------------------------------------------------
    # Doble de la ventana: los metodos reales se prueban sin pantalla.
    # ------------------------------------------------------------------
    class _VentanaFalsa:
        def __init__(self, gui, client, config=None, source_path=None):
            self.gui = gui
            self.client = client
            self.source_path = source_path
            self.config = config if config is not None else {}
            self.config_path = Path("/no/existe/config.toml")
            self.daemon_online = False
            self.status = {}
            self._preview_dir = None
            self._preview_cache_key = None
            self._anim_origen = None
            self.actualizaciones = 0
            self.textura = None

        # Metodos reales de LcdWindow, sobre el doble.
        def _socket_path(self):
            return self.gui.LcdWindow._socket_path(self)

        def _ensure_client(self):
            return self.gui.LcdWindow._ensure_client(self)

        def _source_path(self):
            return self.source_path

        def _update_status_widgets(self):
            self.actualizaciones += 1

        def _on_status_result(self, response):
            return self.gui.LcdWindow._on_status_result(self, response)

        def _preview_is_gif(self):
            return self.gui.LcdWindow._preview_is_gif(self)

        def _preview_dir_path(self):
            return self.gui.LcdWindow._preview_dir_path(self)

        def _on_close_request(self, *args):
            return self.gui.LcdWindow._on_close_request(self, *args)

        def _set_texture(self, path):
            self.textura = path

        def _cleanup_preview_dir(self):
            return self.gui.LcdWindow._cleanup_preview_dir(self)

        def _stop_gif_animation(self):
            return self.gui.LcdWindow._stop_gif_animation(self)

        def _preview_cache_key_for(self, mode):
            return self.gui.LcdWindow._preview_cache_key_for(self, mode)

        def _preview_name(self, mode):
            return self.gui.LcdWindow._preview_name(self, mode)

    class _FilaFalsa:
        def __init__(self, indice):
            self.indice = indice

        def get_selected(self):
            return self.indice

    class _EtiquetaFalsa:
        def __init__(self):
            self.texto = ""

        def set_text(self, texto):
            self.texto = texto

    def _ventana(self, client=None, **kwargs):
        from lcdtuf.client import ControlClient

        if client is None:
            client = ControlClient("/run/lcd-tuf/control.sock")
        return self._VentanaFalsa(self.gui, client, **kwargs)

    # ------------------------------------------------------------------
    # T31: el poll no bloquea
    # ------------------------------------------------------------------
    def test_el_poll_de_estado_no_bloquea(self):
        import threading

        class ClienteLento:
            def __init__(self):
                self.empezado = threading.Event()
                self.liberar = threading.Event()
                self.terminado = threading.Event()
                self.hilo = None
                self.timeout = None
                self.socket_path = "/run/lcd-tuf/control.sock"

            def request(self, payload, timeout=None):
                self.hilo = threading.get_ident()
                self.timeout = timeout
                self.empezado.set()
                self.liberar.wait(5.0)
                self.terminado.set()
                return {"ok": True, "status": {"state": "enviando"}}

        cliente = ClienteLento()
        ventana = self._ventana(cliente)
        import time

        inicio = time.monotonic()
        self.assertTrue(self.gui.LcdWindow._poll_status(ventana))
        self.assertLess(time.monotonic() - inicio, 0.2,
                        "el poll no puede esperar al daemon")
        self.assertTrue(cliente.empezado.wait(2.0))
        self.assertFalse(cliente.terminado.is_set())
        self.assertNotEqual(cliente.hilo, threading.get_ident(),
                            "la peticion va en otro hilo")
        # El poll usa el timeout corto.
        self.assertEqual(cliente.timeout, self.gui.STATUS_TIMEOUT)
        cliente.liberar.set()

    def test_una_respuesta_con_error_no_es_daemon_en_linea(self):
        ventana = self._ventana()
        self.gui.LcdWindow._on_status_result(
            ventana, {"ok": False, "error": "algo fallo"})
        self.assertFalse(ventana.daemon_online)
        self.assertEqual(ventana.status, {})
        self.assertEqual(ventana.actualizaciones, 1)

    def test_una_respuesta_correcta_deja_el_daemon_en_linea(self):
        ventana = self._ventana()
        self.gui.LcdWindow._on_status_result(
            ventana, {"ok": True, "status": {"state": "enviando"}})
        self.assertTrue(ventana.daemon_online)
        self.assertEqual(ventana.status, {"state": "enviando"})

    def test_un_daemon_caido_no_revienta(self):
        ventana = self._ventana()
        # None es lo que llega cuando el daemon no esta: no debe raises.
        self.gui.LcdWindow._on_status_result(ventana, None)
        self.assertFalse(ventana.daemon_online)
        self.assertEqual(ventana.status, {})

    # ------------------------------------------------------------------
    # T35: el socket puede cambiar
    # ------------------------------------------------------------------
    def test_el_cliente_se_recrea_si_cambia_el_socket(self):
        from lcdtuf.client import ControlClient

        cliente = ControlClient("/run/lcd-tuf/control.sock")
        ventana = self._ventana(cliente, config={
            "daemon": {"socket_path": "/run/otro/control.sock"}})
        nuevo = self.gui.LcdWindow._ensure_client(ventana)
        self.assertIsNot(nuevo, cliente)
        self.assertEqual(nuevo.socket_path, "/run/otro/control.sock")
        # Y si la ruta no cambia, se reutiliza.
        otro = self.gui.LcdWindow._ensure_client(ventana)
        self.assertIs(otro, nuevo)

    def test_el_socket_se_relee_del_toml(self):
        with tempfile.TemporaryDirectory() as tmp:
            ruta = Path(tmp) / "config.toml"
            nuevo_socket = Path(tmp) / "otro.sock"
            ruta.write_text(f'[daemon]\nsocket_path = "{nuevo_socket}"\n',
                            encoding="utf-8")
            ventana = self._ventana(config={
                "daemon": {"socket_path": "/run/viejo.sock"}})
            ventana.config_path = ruta
            self.assertEqual(self.gui.LcdWindow._socket_path(ventana),
                             str(nuevo_socket))

    # ------------------------------------------------------------------
    # T34: directorio privado para la vista previa
    # ------------------------------------------------------------------
    def test_el_directorio_de_la_vista_previa_es_privado(self):
        import os
        import stat

        directorio = self.gui.new_preview_dir()
        try:
            modo = stat.S_IMODE(os.stat(directorio).st_mode)
            self.assertEqual(modo, 0o700)
            self.assertEqual(directorio.parent, Path(tempfile.gettempdir()))
            # Nada de la ruta predecible de antes.
            self.assertNotEqual(directorio.name, "lcd-tuf-preview")
            self.assertNotEqual(directorio,
                                Path(tempfile.gettempdir()) / "lcd-tuf-preview")
        finally:
            import shutil

            shutil.rmtree(directorio, ignore_errors=True)

    def test_el_directorio_se_borra_al_cerrar_la_ventana(self):
        import shutil

        ventana = self._ventana()
        directorio = ventana._preview_dir_path()
        self.assertTrue(directorio.exists())
        ventana._on_close_request()
        self.assertFalse(directorio.exists())
        self.assertIsNone(ventana._preview_dir)
        # Y no falla si se llama dos veces.
        ventana._on_close_request()
        shutil.rmtree(directorio, ignore_errors=True)

    def test_la_gui_no_usa_la_ruta_predecible_de_tmp(self):
        texto = (REPO / "lcdtuf" / "gui.py").read_text(encoding="utf-8")
        self.assertNotIn('"lcd-tuf-preview"', texto)
        self.assertNotIn("gettempdir() /", texto)

    # ------------------------------------------------------------------
    # Plan 4.1 y 4.2: la vista previa local no se rehace cada segundo
    # ------------------------------------------------------------------
    def test_la_vista_previa_no_se_regenera_si_el_origen_no_cambia(self):
        from PIL import Image

        from lcdtuf import imaging

        with tempfile.TemporaryDirectory() as tmp:
            origen = Path(tmp) / "panel.jpg"
            Image.new("RGB", (320, 320), (10, 20, 30)).save(origen)
            ventana = self._ventana(source_path=origen)
            ventana.mode_row = self._FilaFalsa(0)
            ventana.preview_caption = self._EtiquetaFalsa()
            llamadas = []
            real = imaging.convert_image

            def contando(source, destino, *args, **kwargs):
                llamadas.append(destino)
                # Se hace la conversion sin ffmpeg: aqui solo importa el
                # numero de veces que se regenera la vista previa.
                Image.new("RGB", (320, 320), (10, 20, 30)).save(destino)

            imaging.convert_image = contando
            try:
                self.gui.LcdWindow._render_local_preview(ventana)
                self.gui.LcdWindow._render_local_preview(ventana)
            finally:
                imaging.convert_image = real
            self.assertEqual(len(llamadas), 1,
                             "la vista previa no se rehace cada segundo")
            # Si el origen cambia, se vuelve a generar.
            import os

            os.utime(origen, (0, 0))
            imaging.convert_image = contando
            try:
                self.gui.LcdWindow._render_local_preview(ventana)
            finally:
                imaging.convert_image = real
            self.assertEqual(len(llamadas), 2)

    def test_el_gif_no_se_reabre_cada_segundo(self):
        ventana = self._ventana(source_path=Path("/tmp/cortina.gif"))
        ventana.mode_row = self._FilaFalsa(1)  # modo gif
        ventana.preview_caption = self._EtiquetaFalsa()
        arrancadas = []

        def arrancando(path):
            arrancadas.append(path)
            ventana._anim_origen = str(path)
            return True

        ventana._start_gif_animation = arrancando
        self.gui.LcdWindow._render_local_preview(ventana)
        self.gui.LcdWindow._render_local_preview(ventana)
        self.assertEqual(len(arrancadas), 1,
                         "el GIF no se vuelve a abrir cada segundo")


class TestTiemposDeFfmpeg(unittest.TestCase):
    def test_todas_las_llamadas_a_ffmpeg_tienen_tope(self):
        """Un ffmpeg colgado no puede tumbar el motor."""
        import ast
        from pathlib import Path as P

        for modulo in ("lcdtuf/imaging.py", "lcdtuf/gifcheck.py"):
            arbol = ast.parse((P("/home/luis/Documentos/lcd-tuf") / modulo)
                              .read_text(encoding="utf-8"))
            for nodo in ast.walk(arbol):
                if not isinstance(nodo, ast.Call):
                    continue
                func = nodo.func
                if not (isinstance(func, ast.Attribute)
                        and func.attr == "run"):
                    continue
                if not (isinstance(func.value, ast.Name)
                        and func.value.id == "subprocess"):
                    continue
                claves = {kw.arg for kw in nodo.keywords}
                self.assertIn("timeout", claves,
                              f"{modulo}: subprocess.run sin timeout")
                self.assertTrue(
                    any(kw.arg == "timeout" for kw in nodo.keywords),
                    f"{modulo}: timeout vacio")

    def test_un_ffmpeg_colgado_da_un_error_claro(self):
        with tempfile.TemporaryDirectory() as tmp:
            origen = Path(tmp) / "panel.png"
            from PIL import Image

            Image.new("RGB", (320, 320)).save(origen)
            real = imaging.subprocess.run

            def colgado(cmd, *args, **kwargs):
                raise subprocess.TimeoutExpired(cmd, 30)

            imaging.subprocess.run = colgado
            try:
                with self.assertRaises(imaging.ImageError):
                    imaging.convert_image(origen, Path(tmp) / "salida.jpg", 0)
            finally:
                imaging.subprocess.run = real

    def test_extraer_un_gif_inexistente_da_un_error_claro(self):
        with tempfile.TemporaryDirectory() as tmp:
            if not imaging.FFMPEG:
                self.skipTest("ffmpeg no disponible")
            with self.assertRaises(imaging.ImageError):
                imaging.extract_gif_frames(Path(tmp) / "no-existe.gif",
                                          Path(tmp) / "salida")

    def test_extraer_un_gif_crea_el_directorio_de_salida(self):
        if not imaging.FFMPEG:
            self.skipTest("ffmpeg no disponible")
        gif = Path("/home/luis/Documentos/lcd-tuf/gamer.gif")
        if not gif.exists():
            self.skipTest("no hay gif de prueba")
        with tempfile.TemporaryDirectory() as tmp:
            salida = Path(tmp) / "no" / "existe"
            cuadros = imaging.extract_gif_frames(gif, salida)
            self.assertTrue(cuadros)
            self.assertTrue(salida.is_dir())


class TestSensores(unittest.TestCase):
    def test_lee_todos_los_sensores_de_un_hwmon(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp) / "hwmon"
            hw = raiz / "hwmon0"
            hw.mkdir(parents=True)
            (hw / "name").write_text("coretemp\n", encoding="utf-8")
            (hw / "temp1_input").write_text("45000\n", encoding="utf-8")
            (hw / "temp1_label").write_text("Core 0\n", encoding="utf-8")
            (hw / "temp2_input").write_text("47000\n", encoding="utf-8")
            (hw / "temp2_label").write_text("Core 1\n", encoding="utf-8")
            real = sensors.HWMON_DIR
            sensors.HWMON_DIR = raiz
            try:
                temps = sensors.read_temps()
            finally:
                sensors.HWMON_DIR = real
            self.assertEqual(temps.get("coretemp"), 45)
            self.assertEqual(temps.get("coretemp/Core 0"), 45)
            self.assertEqual(temps.get("coretemp/Core 1"), 47)

    def test_ignora_los_valores_basura(self):
        with tempfile.TemporaryDirectory() as tmp:
            raiz = Path(tmp) / "hwmon"
            hw = raiz / "hwmon0"
            hw.mkdir(parents=True)
            (hw / "name").write_text("raro\n", encoding="utf-8")
            (hw / "temp1_input").write_text("no es un numero\n",
                                            encoding="utf-8")
            real = sensors.HWMON_DIR
            sensors.HWMON_DIR = raiz
            try:
                temps = sensors.read_temps()
            finally:
                sensors.HWMON_DIR = real
            self.assertNotIn("raro", temps)

    def test_el_muestreador_de_cpu_no_se_pisa_entre_consumidores(self):
        """Cada consumidor usa su propia muestra anterior."""
        primero = sensors.CpuSampler()
        segundo = sensors.CpuSampler()
        self.assertIsNone(primero.read())
        self.assertIsNone(segundo.read())
        # Cada uno guardo su propia muestra: el segundo no parte de la
        # del primero, asi que no se pisan.
        self.assertIsNotNone(primero._last)
        self.assertIsNotNone(segundo._last)
        self.assertIsNot(primero._last, segundo._last)


class TestParadaOrdenada(unittest.TestCase):
    def test_la_configuracion_invalida_se_avisa(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            config_path.write_text(
                '[display]\nmode = "image"\n'
                '[dashboard]\ntime_format = "25h"\n'
                'temperature_unit = "kelvin"\n',
                encoding="utf-8")
            config = config_mod.load_config(config_path)
            problemas = config_mod.validate_config(config, config_path)
            self.assertTrue(any("time_format" in p for p in problemas))
            self.assertTrue(any("temperature_unit" in p for p in problemas))

    def test_el_modo_y_el_fichero_tienen_que_contar_lo_mismo(self):
        with tempfile.TemporaryDirectory() as tmp:
            config_path = Path(tmp) / "config.toml"
            foto = Path(tmp) / "foto.png"
            foto.write_bytes(b"\x89PNG\r\n\x1a\n")
            config_path.write_text(
                '[display]\nmode = "gif"\n[source]\npath = "./foto.png"\n',
                encoding="utf-8")
            config = config_mod.load_config(config_path)
            problemas = config_mod.validate_config(config, config_path)
            self.assertTrue(any("no es un GIF" in p for p in problemas))
            # Sin la ruta del TOML no se puede comprobar nada: no se avisa.
            self.assertEqual(config_mod.validate_config(config), [])

    def test_el_runtime_dir_existente_no_cambia_de_permisos(self):
        """El TOML no puede relajar los permisos de un directorio de root."""
        import os
        import stat as stat_mod

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "run"
            runtime.mkdir(mode=0o700)
            os.chmod(runtime, 0o700)
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=runtime / "control.sock",
                runtime_dir=runtime,
                preview_path=runtime / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._prepare_runtime_dir()
            modo = stat_mod.S_IMODE(os.stat(runtime).st_mode)
            self.assertEqual(modo, 0o700,
                             "un directorio que ya existia no se toca")

    def test_el_runtime_dir_nuevo_si_lleva_permisos(self):
        import os
        import stat as stat_mod

        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            runtime = Path(tmp) / "run"
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=runtime / "control.sock",
                runtime_dir=runtime,
                preview_path=runtime / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            daemon._prepare_runtime_dir()
            modo = stat_mod.S_IMODE(os.stat(runtime).st_mode)
            self.assertEqual(modo, 0o755)

    def test_el_daemon_espera_al_hilo_del_motor(self):
        from lcdtuf import daemon as daemon_mod

        with tempfile.TemporaryDirectory() as tmp:
            config = config_mod.default_config()
            daemon = daemon_mod.LcdDaemon(
                config, None,
                socket_path=Path(tmp) / "control.sock",
                runtime_dir=Path(tmp),
                preview_path=Path(tmp) / "preview.png",
            )
            self.addCleanup(daemon.engine.close)
            parado = threading.Event()

            def motor():
                parado.wait(2.0)

            hilo = threading.Thread(target=motor, name="engine")
            daemon._threads.append(hilo)
            hilo.start()
            daemon.stop()
            self.assertFalse(hilo.is_alive(),
                             "el motor deberia haberse parado antes de limpiar")


class TestPrepararFueraDelLock(unittest.TestCase):
    def test_preparar_no_toma_el_lock_del_motor(self):
        """Con el lock tomado, el bucle de envio no puede escribir nada."""
        import threading

        from lcdtuf import engine as engine_mod
        from lcdtuf import imaging
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            origen = Path(tmp) / "panel.png"
            Image.new("RGB", (320, 320)).save(origen)
            config = config_mod.default_config()
            config["display"]["mode"] = "image"
            config["source"]["path"] = str(origen)
            motor = engine_mod.DisplayEngine(config, None, None)
            self.addCleanup(motor.close)

            libre = {}
            real = imaging.convert_image

            def lento(input_path, output_path, rotate_degrees=0,
                      quality_key=None):
                # Otro hilo intenta coger el lock del motor mientras se
                # convierte: si puede, el lock no estaba tomado.
                resultado = {}

                def otro():
                    resultado["libre"] = motor._lock.acquire(timeout=0.5)
                    if resultado.get("libre"):
                        motor._lock.release()

                hilo = threading.Thread(target=otro)
                hilo.start()
                hilo.join()
                libre.update(resultado)
                return real(input_path, output_path, rotate_degrees,
                            quality_key)

            imaging.convert_image = lento
            try:
                motor.prepare()
            finally:
                imaging.convert_image = real
            self.assertTrue(libre.get("libre"),
                            "prepare no debe tomar el lock del motor")
            self.assertTrue(motor._static_packets)
