"""Protocolo HID del LCD ASUS (interfaz 0 = init, interfaz 1 = imagen).

Documentado en docs/protocol.md. Solo depende de la libreria estandar:
el acceso al dispositivo se hace con os.read/os.write sobre /dev/hidrawN.
"""

# Copyright (C) 2026 Luis
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

import os
import select
import time
from pathlib import Path

VID = 0x0B05
DEFAULT_PID = 0x1C7B

INIT_LEN = 440
BULK_LEN = 1024
PAYLOAD_LEN = BULK_LEN - 4
ACK_LEN = 16
MAX_CHUNKS = 39

INIT_PACKET = bytes([0x12, 0x01, 0x00, 0x80, 0x64] + [0] * (INIT_LEN - 5))


def build_init_packet(brightness: int = 100) -> bytes:
    """Paquete de sesion de 440 bytes.

    Los bytes 0-3 son la cabecera (12 01 00 80) y el byte 4 es el brillo
    del panel en porcentaje (0-100). El resto va a cero.
    """
    value = max(0, min(100, int(brightness)))
    return bytes([0x12, 0x01, 0x00, 0x80, value] + [0] * (INIT_LEN - 5))
ACK_SIGNATURE = bytes([0x08, 0x81] + [0] * 14)
FIRST_HEADER_BYTE = 0x08
FIRST_HEADER_SUFFIX = bytes([0x00, 0x80])
CONT_HEADER_SUFFIX = bytes([0x00, 0x00])


class DeviceNotFound(RuntimeError):
    """No se encontraron los nodos hidraw del refrigerador."""


class DeviceError(RuntimeError):
    """El dispositivo se Desconecto o respondio algo inesperado."""


def find_ancestor_with(path: Path, name: str) -> Path | None:
    """Busca un fichero hacia arriba en el arbol de sysfs."""
    current = Path(path).resolve()
    for candidate in [current, *current.parents]:
        f = candidate / name
        if f.exists():
            return candidate
    return None


def load_hid_id(device_dir: Path):
    """Devuelve (vid, pid) del dispositivo HID o (None, None)."""
    uevent = device_dir / "uevent"
    if uevent.exists():
        text = uevent.read_text().strip()
        for line in text.splitlines():
            if line.startswith("HID_ID="):
                _, payload = line.split("=", 1)
                parts = payload.split(":")
                if len(parts) == 3:
                    try:
                        return int(parts[1], 16), int(parts[2], 16)
                    except ValueError:
                        return None, None
    usb_node = find_ancestor_with(device_dir, "idVendor")
    if usb_node is None:
        return None, None
    try:
        vid_text = (usb_node / "idVendor").read_text().strip()
        pid_text = (usb_node / "idProduct").read_text().strip()
    except OSError:
        return None, None
    return int(vid_text, 16), int(pid_text, 16)


def load_interface_number(device_dir: Path):
    """Numero de interfaz HID (0 = init, 1 = bulk) o None."""
    node = find_ancestor_with(device_dir, "bInterfaceNumber")
    if node is None:
        return None
    raw = (node / "bInterfaceNumber").read_text().strip()
    try:
        return int(raw, 16)
    except ValueError:
        try:
            return int(raw)
        except ValueError:
            return None


def find_devices(pid: int = DEFAULT_PID, vid: int = VID,
                init_iface: int = 0, bulk_iface: int = 1):
    """Localiza los nodos hidraw de init y bulk del refrigerador.

    Devuelve (init_path, bulk_path); cada uno puede ser None.
    """
    init_node = bulk_node = None
    hidraw_dir = Path("/sys/class/hidraw")
    if not hidraw_dir.exists():
        return None, None
    for entry in sorted(hidraw_dir.glob("hidraw*")):
        try:
            device_dir = (entry / "device").resolve()
        except OSError:
            continue
        dev_vid, dev_pid = load_hid_id(device_dir)
        if dev_vid != vid or dev_pid != pid:
            continue
        iface = load_interface_number(device_dir)
        devnode = Path("/dev") / entry.name
        if iface == init_iface and init_node is None:
            init_node = devnode
        elif iface == bulk_iface and bulk_node is None:
            bulk_node = devnode
    return init_node, bulk_node


def rebind_usbhid(vid: int = VID, pid: int = DEFAULT_PID) -> list[str]:
    """Re-ata las interfaces HID del dispositivo al driver usbhid.

    Tras un suspend/resume el kernel puede dejar las interfaces del
    refrigerador desatadas, y entonces no aparecen los nodos hidraw.
    Requiere root (el daemon corre como root).

    Devuelve la lista de interfaces re-atadas.
    """
    devices = Path("/sys/bus/usb/devices")
    driver = Path("/sys/bus/usb/drivers/usbhid")
    bind_path = driver / "bind"
    if not devices.exists() or not bind_path.exists():
        return []
    if os.geteuid() != 0:
        return []

    bound: list[str] = []
    for dev in sorted(devices.iterdir()):
        if not dev.is_dir() or ":" in dev.name:
            continue
        try:
            dev_vid = (dev / "idVendor").read_text().strip().lower()
            dev_pid = (dev / "idProduct").read_text().strip().lower()
        except OSError:
            continue
        if dev_vid != f"{vid:04x}" or dev_pid != f"{pid:04x}":
            continue
        for iface in sorted(devices.glob(f"{dev.name}:*")):
            if not iface.is_dir():
                continue
            if (driver / iface.name).exists():
                continue  # ya esta atada
            try:
                with open(bind_path, "w") as fh:
                    fh.write(iface.name)
            except OSError:
                continue
            bound.append(iface.name)
    return bound


def prepare_packets(jpeg_data: bytes) -> list[bytes]:
    """Divide el JPEG en paquetes HID de 1024 bytes con cabecera de 4 bytes."""
    if len(jpeg_data) > MAX_CHUNKS * PAYLOAD_LEN:
        raise ValueError(
            f"Image too large: {len(jpeg_data)} bytes exceeds {MAX_CHUNKS} chunks"
        )
    chunk_count = -(-len(jpeg_data) // PAYLOAD_LEN)
    packets = []
    for i in range(chunk_count):
        start = i * PAYLOAD_LEN
        end = min(start + PAYLOAD_LEN, len(jpeg_data))
        chunk = jpeg_data[start:end]
        if i == 0:
            header = bytes([FIRST_HEADER_BYTE, chunk_count]) + FIRST_HEADER_SUFFIX
        else:
            header = bytes([FIRST_HEADER_BYTE, i]) + CONT_HEADER_SUFFIX
        packet = header + chunk
        if len(packet) < BULK_LEN:
            packet = packet + bytes(BULK_LEN - len(packet))
        packets.append(packet)
    return packets


def read_exact(fd, length: int, timeout: float = 2.0) -> bytes:
    """Lee exactamente `length` bytes del dispositivo.

    Una lectura puede devolver menos de lo pedido: si eso ocurre, se
    acumula hasta completar o hasta agotar el timeout. Devolver una
    lectura parcial hacia que el ack pareciese no haber llegado.
    """
    deadline = time.monotonic() + timeout
    buffer = bytearray()
    while len(buffer) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for device")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        data = os.read(fd, length - len(buffer))
        if not data:
            raise TimeoutError("El dispositivo cerro la conexion")
        buffer += data
    return bytes(buffer)


def drain(fd) -> None:
    """Descarta datos pendientes del dispositivo."""
    while True:
        ready, _, _ = select.select([fd], [], [], 0)
        if not ready:
            return
        try:
            os.read(fd, 4096)
        except BlockingIOError:
            return
        except OSError:
            return


def write_exact(fd, data: bytes) -> None:
    total = 0
    view = memoryview(data)
    while total < len(data):
        written = os.write(fd, view[total:])
        if written <= 0:
            raise OSError("Write failed")
        total += written


class DeviceSession:
    """Sesion abierta contra el refrigerador (init + bulk)."""

    def __init__(self, init_path: Path, bulk_path: Path):
        self.init_path = Path(init_path)
        self.bulk_path = Path(bulk_path)
        self.init_fd: int | None = None
        self.bulk_fd: int | None = None

    @property
    def is_open(self) -> bool:
        return self.init_fd is not None and self.bulk_fd is not None

    def open(self) -> None:
        if self.is_open:
            return
        self.init_fd = os.open(str(self.init_path), os.O_RDWR)
        try:
            self.bulk_fd = os.open(str(self.bulk_path), os.O_RDWR | os.O_NONBLOCK)
        except OSError:
            os.close(self.init_fd)
            self.init_fd = None
            raise

    def close(self) -> None:
        for attr in ("bulk_fd", "init_fd"):
            fd = getattr(self, attr)
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
                setattr(self, attr, None)

    def __enter__(self):
        self.open()
        return self

    def __exit__(self, *exc):
        self.close()
        return False

    def send_init(self, brightness: int = 100) -> None:
        """Envia el paquete de sesion de 440 bytes (interfaz 0).

        El byte 4 del paquete lleva el brillo del panel en porcentaje.
        """
        if not self.is_open:
            raise DeviceError("Sesion cerrada")
        write_exact(self.init_fd, build_init_packet(brightness))

    def send(self, packets: list[bytes], send_init: bool = True,
             ack_timeout: float = 2.0, brightness: int = 100) -> bool:
        """Envia la imagen. Devuelve True si el dispositivo confirmo con ack."""
        if not self.is_open:
            raise DeviceError("Sesion cerrada")
        drain(self.bulk_fd)
        if send_init:
            write_exact(self.init_fd, build_init_packet(brightness))
        for pkt in packets:
            write_exact(self.bulk_fd, pkt)
        if ack_timeout <= 0:
            return False
        try:
            ack = read_exact(self.bulk_fd, ACK_LEN, ack_timeout)
        except TimeoutError:
            return False
        return len(ack) == ACK_LEN and ack == ACK_SIGNATURE
