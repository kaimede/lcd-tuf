"""Pruebas basicas del nucleo de lcd-tuf.

    python3 -m unittest discover -s tests -v
"""

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lcdtuf import config as config_mod
from lcdtuf import dashboard, imaging
from lcdtuf.protocol import (
    ACK_SIGNATURE,
    BULK_LEN,
    INIT_LEN,
    INIT_PACKET,
    MAX_CHUNKS,
    PAYLOAD_LEN,
    prepare_packets,
)

REPO = Path(__file__).resolve().parent.parent


class TestProtocol(unittest.TestCase):
    def test_init_packet(self):
        self.assertEqual(len(INIT_PACKET), INIT_LEN)
        self.assertEqual(INIT_PACKET[:5], bytes([0x12, 0x01, 0x00, 0x80, 0x64]))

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
