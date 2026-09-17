#!/usr/bin/env python3
import argparse, json, os, select, subprocess, sys, tempfile, time
from pathlib import Path

VID = 0x0b05
INIT_LEN = 440
BULK_LEN = 1024
PAYLOAD_LEN = BULK_LEN - 4
ACK_LEN = 16
MAX_CHUNKS = 39
MIN_FRAME_DELAY = 0.05
MAX_FRAME_DELAY = 2.0
INIT_PACKET = bytes([0x12, 0x01, 0x00, 0x80, 0x64] + [0] * (INIT_LEN - 5))
ACK_SIGNATURE = bytes([0x08, 0x81] + [0] * 14)
FIRST_HEADER_BYTE = 0x08
FIRST_HEADER_SUFFIX = bytes([0x00, 0x80])
CONT_HEADER_SUFFIX = bytes([0x00, 0x00])


def find_ancestor_with(path: Path, name: str) -> Path | None:
    current = path.resolve()
    for candidate in [current, *current.parents]:
        f = candidate / name
        if f.exists():
            return candidate
    return None


def load_hid_id(device_dir: Path):
    uevent = device_dir / "uevent"
    if uevent.exists():
        text = uevent.read_text().strip()
        for line in text.splitlines():
            if line.startswith("HID_ID="):
                _, payload = line.split("=", 1)
                parts = payload.split(":")
                if len(parts) == 3:
                    return int(parts[1], 16), int(parts[2], 16)
    usb_node = find_ancestor_with(device_dir, "idVendor")
    if usb_node is None:
        return None, None
    vid_text = (usb_node / "idVendor").read_text().strip()
    pid_text = (usb_node / "idProduct").read_text().strip()
    return int(vid_text, 16), int(pid_text, 16)


def load_interface_number(device_dir: Path):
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


def find_devices(pid: int):
    init = bulk = None
    for dir in sorted(Path("/sys/class/hidraw").glob("hidraw*")):
        devnode = Path("/dev") / dir.name
        device_dir = (dir / "device").resolve()
        vid, devpid = load_hid_id(device_dir)
        if vid != VID or devpid != pid:
            continue
        iface = load_interface_number(device_dir)
        if iface == 0 and init is None:
            init = devnode
        elif iface == 1 and bulk is None:
            bulk = devnode
    return init, bulk


def convert_image(input_path: Path, tmp_dir: Path, rotate_degrees: int = 0) -> Path:
    output = tmp_dir / "screen.jpg"
    vf = "scale=320:320"
    if rotate_degrees:
        vf += f",rotate={rotate_degrees}*PI/180"
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(input_path),
            "-frames:v", "1",
            "-vf", vf,
            "-c:v", "mjpeg",
            "-pix_fmt", "yuvj420p",
            "-huffman", "default",
            "-q:v", "2",
            str(output),
        ],
        check=True,
        capture_output=True,
    )
    return output


def frame_timestamps(input_path: Path) -> list[float]:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error", "-select_streams", "v:0",
            "-show_entries", "frame=pts_time", "-of", "csv=p=0",
            str(input_path),
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    times = []
    for line in result.stdout.strip().splitlines():
        if not line:
            continue
        try:
            times.append(float(line))
        except ValueError:
            pass
    return times


def frame_delays(input_path: Path) -> list[float]:
    pts = frame_timestamps(input_path)
    if len(pts) <= 1:
        return []
    delays = []
    for i in range(len(pts) - 1):
        delay = pts[i + 1] - pts[i]
        if delay <= 0:
            delay = MIN_FRAME_DELAY
        delays.append(max(MIN_FRAME_DELAY, min(delay, MAX_FRAME_DELAY)))
    if len(delays) > 1:
        avg = sum(delays) / len(delays)
    else:
        avg = MIN_FRAME_DELAY
    delays.append(max(MIN_FRAME_DELAY, min(avg, MAX_FRAME_DELAY)))
    return delays


def extract_gif_frames(input_path: Path, tmp_dir: Path, rotate_degrees: int = 0):
    vf = "scale=320:320"
    if rotate_degrees:
        vf += f",rotate={rotate_degrees}*PI/180"
    subprocess.run(
        [
            "ffmpeg", "-y", "-i", str(input_path),
            "-vf", vf,
            "-c:v", "mjpeg",
            "-pix_fmt", "yuvj420p",
            "-huffman", "default",
            "-q:v", "2",
            str(tmp_dir / "frame_%04d.jpg"),
        ],
        check=True,
        capture_output=True,
    )
    frames = sorted(tmp_dir.glob("frame_*.jpg"))
    delays = frame_delays(input_path)
    if len(frames) != len(delays):
        delays = [MAX_FRAME_DELAY] * len(frames)
    return list(zip(frames, delays))


def read_temps() -> dict:
    result = {}
    for hw_dir in Path("/sys/class/hwmon").glob("hwmon*"):
        name_file = hw_dir / "name"
        if not name_file.exists():
            continue
        name = name_file.read_text().strip()
        try:
            for temp_idx in (1,):
                input_file = hw_dir / f"temp{temp_idx}_input"
                if input_file.exists():
                    value = int(input_file.read_text().strip()) // 1000
                    break
            else:
                continue
        except (OSError, ValueError):
            continue
        result[name] = value
    return result


def find_font(family: str):
    for candidate in [
        f"/usr/share/fonts/TTF/DejaVu{family}.ttf",
        f"/usr/share/fonts/dejavu/DejaVu{family}.ttf",
        "/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf",
    ]:
        if Path(candidate).exists():
            return candidate
    return None


def render_temps_image(out_path: Path, rotate_degrees: int = 0) -> Path:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("Error: --temps requires Pillow (python3 -m pip install pillow)", file=sys.stderr)
        sys.exit(1)
    temps = read_temps()

    font_bold_path = find_font("Sans-Bold")
    font_base_path = find_font("Sans")
    font_title = ImageFont.truetype(font_bold_path, 26) if font_bold_path else ImageFont.load_default()
    font_label = ImageFont.truetype(font_bold_path, 17) if font_bold_path else ImageFont.load_default()
    font_big = ImageFont.truetype(font_bold_path, 62) if font_bold_path else ImageFont.load_default()
    font_small = ImageFont.truetype(font_bold_path, 36) if font_bold_path else ImageFont.load_default()
    font_chip = ImageFont.truetype(font_base_path, 15) if font_base_path else ImageFont.load_default()

    bg = (14, 16, 21)
    img = Image.new("RGB", (320, 320), bg)
    draw = ImageDraw.Draw(img)

    def center_text(y: int, text: str, font, fill, cy: int = None):
        box = draw.textbbox((0, 0), text, font=font)
        w = box[2] - box[0]
        h = box[3] - box[1]
        x = (320 - w) // 2
        if cy is None:
            cy = y
        draw.text((x, cy - h // 2), text, font=font, fill=fill)

    center_text(16, "MONITOR", font_label, (150, 160, 175))

    def fmt(value):
        return f"{value}°C" if value is not None else "--°"

    cpu = temps.get("k10temp")
    gpu = temps.get("amdgpu")
    nvme = temps.get("nvme")

    center_text(96, "CPU", font_small, (255, 170, 40))
    center_text(160, fmt(cpu), font_big, (255, 255, 255))
    draw.line([(24, 212), (296, 212)], fill=(46, 52, 62), width=2)

    chips = [("GPU", gpu, (255, 110, 110)), ("NVME", nvme, (120, 210, 255))]
    for i, (label, value, color) in enumerate(chips):
        cx = 92 if i == 0 else 230
        box = draw.textbbox((0, 0), label, font=font_chip)
        w = box[2] - box[0]
        draw.text((cx - w // 2, 238), label, font=font_chip, fill=(150, 160, 175))
        box = draw.textbbox((0, 0), fmt(value), font=font_small)
        w = box[2] - box[0]
        draw.text((cx - w // 2, 262), fmt(value), font=font_small, fill=color)

    img.save(out_path)
    return out_path


def overlay_temps_image(input_path: Path, tmp_dir: Path, rotate_degrees: int = 0) -> Path:
    try:
        from PIL import Image, ImageDraw, ImageFont
    except ImportError:
        print("Error: --overlay requires Pillow (python3 -m pip install pillow)", file=sys.stderr)
        sys.exit(1)
    temps = read_temps()

    try:
        im = Image.open(input_path).convert("RGB")
    except Exception as e:
        print(f"Error: cannot open {input_path}: {e}", file=sys.stderr)
        sys.exit(1)
    if rotate_degrees:
        im = im.rotate(-rotate_degrees, expand=True)
    im = im.resize((320, 320), Image.LANCZOS).convert("RGBA")

    font_bold_path = find_font("Sans-Bold")
    font_chip = ImageFont.truetype(font_bold_path, 18) if font_bold_path else ImageFont.load_default()

    def fmt(value):
        return f"{value}°" if value is not None else "--°"

    cpu = temps.get("k10temp")
    gpu = temps.get("amdgpu")
    nvme = temps.get("nvme")
    text = f"CPU {fmt(cpu)}  GPU {fmt(gpu)}  NVMe {fmt(nvme)}"

    pad_x = 12
    pad_y = 6
    overlay = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    box = draw.textbbox((0, 0), text, font=font_chip)
    tw = box[2] - box[0]
    th = box[3] - box[1]
    bar_bottom = 320 - 8
    bar_top = bar_bottom - th - 2 * pad_y
    draw.rounded_rectangle(
        [pad_x - 8, bar_top, 320 - pad_x + 8, bar_bottom],
        radius=10,
        fill=(0, 0, 0, 165),
    )
    draw.text((pad_x, bar_top + pad_y - box[1]), text, font=font_chip, fill=(255, 255, 255, 255))
    merged = Image.alpha_composite(im, overlay).convert("RGB")

    out_png = tmp_dir / "overlay.png"
    merged.save(out_png)
    return out_png


def open_gif_base(frame_path: Path):
    from PIL import Image
    im = Image.open(frame_path).convert("RGB")
    return im.resize((320, 320), Image.LANCZOS).convert("RGB")


def overlay_temps_on_base(base, rotate_degrees: int = 0):
    from PIL import Image, ImageDraw, ImageFont
    temps = read_temps()
    font_bold_path = find_font("Sans-Bold")
    font_chip = ImageFont.truetype(font_bold_path, 18) if font_bold_path else ImageFont.load_default()

    def fmt(value):
        return f"{value}°" if value is not None else "--°"

    text = f"CPU {fmt(temps.get('k10temp'))}  GPU {fmt(temps.get('amdgpu'))}  NVMe {fmt(temps.get('nvme'))}"

    pad_x = 12
    pad_y = 6
    overlay = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    box = draw.textbbox((0, 0), text, font=font_chip)
    th = box[3] - box[1]
    bar_bottom = 320 - 8
    bar_top = bar_bottom - th - 2 * pad_y
    draw.rounded_rectangle(
        [pad_x - 8, bar_top, 320 - pad_x + 8, bar_bottom],
        radius=10,
        fill=(0, 0, 0, 165),
    )
    draw.text((pad_x, bar_top + pad_y - box[1]), text, font=font_chip, fill=(255, 255, 255, 255))
    if rotate_degrees:
        overlay = overlay.rotate(-rotate_degrees, expand=False)
    return Image.alpha_composite(base.convert("RGBA"), overlay).convert("RGB")


def jpeg_bytes(img) -> bytes:
    import io
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85, subsampling=2)
    return buf.getvalue()


def temps_signature(temps: dict):
    return (temps.get("k10temp"), temps.get("amdgpu"), temps.get("nvme"))


def build_gif_overlay_steps(bases, delays, rotate_degrees: int = 0):
    steps = []
    for idx, (base, delay) in enumerate(zip(bases, delays)):
        jpeg_data = jpeg_bytes(overlay_temps_on_base(base, rotate_degrees))
        packets = prepare_packets(jpeg_data)
        print(f"Frame {idx + 1}: {len(jpeg_data)} bytes, {len(packets)} chunks, {delay:.2f}s (with temp overlay)")
        steps.append((packets, delay))
    return steps


def prepare_packets(jpeg_data: bytes):
    if len(jpeg_data) > MAX_CHUNKS * PAYLOAD_LEN:
        raise ValueError(f"Image too large: {len(jpeg_data)} bytes exceeds {MAX_CHUNKS} chunks")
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


def read_exact(fd, length, timeout=2.0):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out waiting for device")
        ready, _, _ = select.select([fd], [], [], remaining)
        if not ready:
            continue
        data = os.read(fd, length)
        if data:
            return data


def drain(fd):
    while True:
        ready, _, _ = select.select([fd], [], [], 0)
        if not ready:
            return
        try:
            os.read(fd, 4096)
        except BlockingIOError:
            return


def write_exact(fd, data):
    total = 0
    view = memoryview(data)
    while total < len(data):
        written = os.write(fd, view[total:])
        if written <= 0:
            raise OSError("Write failed")
        total += written


def send_image(init_fd, bulk_fd, packets, ack_timeout, send_init=True):
    drain(bulk_fd)
    if send_init:
        write_exact(init_fd, INIT_PACKET)
    for pkt in packets:
        write_exact(bulk_fd, pkt)
    try:
        ack = read_exact(bulk_fd, ACK_LEN, ack_timeout)
    except TimeoutError:
        return False
    if len(ack) != ACK_LEN or ack != ACK_SIGNATURE:
        return False
    return True


def main():
    parser = argparse.ArgumentParser(description="Show an image on the ASUS LCD cooler")
    parser.add_argument("image", nargs="?", type=Path, help="Path to input image (not needed with --temps)")
    parser.add_argument("--interval", type=float, default=2.0, help="Re-upload interval in seconds (default: 2)")
    parser.add_argument("--once", action="store_true", help="Upload once and exit")
    parser.add_argument("--pid", type=int, default=0x1c7b, help="USB Product ID (hex, default 0x1c7b)")
    parser.add_argument("--raw", action="store_true", help="Skip ffmpeg conversion (send JPEG as-is)")
    parser.add_argument("--gif", action="store_true", help="Animate an animated GIF by cycling its frames")
    parser.add_argument("--temps", action="store_true", help="Show live CPU/GPU/NVMe temperatures")
    parser.add_argument("--overlay", action="store_true", help="Show an image with live temperatures overlaid on it")
    parser.add_argument("--rotate", type=int, choices=[0, 90, 180, 270], default=0,
                        help="Rotate the image in degrees (default: 0)")
    parser.add_argument("--init-node", type=Path, help="Explicit init hidraw node")
    parser.add_argument("--bulk-node", type=Path, help="Explicit bulk hidraw node")
    parser.add_argument("--ack-timeout", type=float, default=2.0,
                        help="Seconds to wait for device ack (default: 2)")
    args = parser.parse_args()

    if not args.temps and not args.image:
        parser.error("an image path is required (or use --temps)")

    init_path, bulk_path = find_devices(args.pid)
    if args.init_node:
        init_path = args.init_node
    if args.bulk_node:
        bulk_path = args.bulk_node
    if not init_path or not bulk_path:
        print("Error: could not find both init and bulk hidraw nodes", file=sys.stderr)
        print(f"  init: {init_path}", file=sys.stderr)
        print(f"  bulk: {bulk_path}", file=sys.stderr)
        sys.exit(1)

    print(f"Init node: {init_path}")
    print(f"Bulk node: {bulk_path}")

    if args.gif and args.raw:
        print("Error: --gif and --raw cannot be combined", file=sys.stderr)
        sys.exit(1)
    if args.temps and (args.gif or args.raw):
        print("Error: --temps cannot be combined with --gif or --raw", file=sys.stderr)
        sys.exit(1)
    if args.overlay and (args.temps or args.raw or not args.image):
        print("Error: --overlay needs an image and cannot be combined with --temps or --raw", file=sys.stderr)
        sys.exit(1)

    with tempfile.TemporaryDirectory(prefix="lcdshow-") as tmp_dir:
        tmp = Path(tmp_dir)
        if args.gif:
            frames = extract_gif_frames(args.image, tmp, args.rotate)
            if not frames:
                print("Error: no frames extracted from GIF", file=sys.stderr)
                sys.exit(1)
            steps = []
            if args.overlay:
                bases = [open_gif_base(frame_path) for frame_path, _ in frames]
                steps = build_gif_overlay_steps(bases, [d for _, d in frames], args.rotate)
                print(f"Animated GIF: {len(frames)} frames (with temp overlay)")
            else:
                for frame_path, delay in frames:
                    jpeg_data = frame_path.read_bytes()
                    packets = prepare_packets(jpeg_data)
                    print(f"Frame {frame_path.name}: {len(jpeg_data)} bytes, {len(packets)} chunks, {delay:.2f}s")
                    steps.append((packets, delay))
                print(f"Animated GIF: {len(frames)} frames")
        else:
            if args.temps:
                card_png = render_temps_image(tmp / "card.png", args.rotate)
                jpeg_data = convert_image(card_png, tmp, args.rotate).read_bytes()
                packets = prepare_packets(jpeg_data)
                print(f"Temps image: {len(jpeg_data)} bytes, {len(packets)} chunks")
            elif args.overlay:
                base_png = overlay_temps_image(args.image, tmp, args.rotate)
                jpeg_data = convert_image(base_png, tmp, args.rotate).read_bytes()
                packets = prepare_packets(jpeg_data)
                print(f"Overlay image: {len(jpeg_data)} bytes, {len(packets)} chunks")
            elif args.raw:
                jpeg_data = args.image.read_bytes()
                packets = prepare_packets(jpeg_data)
            else:
                converted = convert_image(args.image, tmp, args.rotate)
                jpeg_data = converted.read_bytes()
                packets = prepare_packets(jpeg_data)
            print(f"Chunks to send: {len(packets)}")
            steps = [(packets, args.interval)]

        init_fd = os.open(str(init_path), os.O_RDWR)
        bulk_fd = os.open(str(bulk_path), os.O_RDWR | os.O_NONBLOCK)
        ack_timeout = 0.0 if args.gif else args.ack_timeout
        last_refresh = 0.0
        gif_overlay_active = args.gif and args.overlay
        last_temps = temps_signature(read_temps()) if gif_overlay_active else None
        OVERLAY_MIN_REFRESH = 15.0
        cycles = 0
        failures = 0
        first = True
        try:
            while True:
                if gif_overlay_active and time.monotonic() - last_refresh >= OVERLAY_MIN_REFRESH:
                    current_temps = temps_signature(read_temps())
                    if current_temps != last_temps:
                        steps = build_gif_overlay_steps(bases, [d for _, d in frames], args.rotate)
                        last_temps = current_temps
                        print(f"Temps overlay refreshed ({len(steps)} frames)")
                    last_refresh = time.monotonic()
                for packets, delay in steps:
                    if args.temps:
                        card_png = render_temps_image(tmp / "card.png", args.rotate)
                        packets = prepare_packets(convert_image(card_png, tmp, args.rotate).read_bytes())
                    elif args.overlay and not args.gif:
                        base_png = overlay_temps_image(args.image, tmp, args.rotate)
                        packets = prepare_packets(convert_image(base_png, tmp, args.rotate).read_bytes())
                    try:
                        ok = send_image(init_fd, bulk_fd, packets, ack_timeout, first)
                    except OSError as e:
                        print(f"Upload error: {e}", file=sys.stderr)
                        ok = False
                    first = False
                    if ok:
                        failures = 0
                        cycles += 1
                        if cycles == 1:
                            print("Upload OK - check your LCD screen!")
                    else:
                        failures += 1
                        if failures <= 3 or not args.gif:
                            print("No ack from device (non-fatal, continuing...)", file=sys.stderr)
                    time.sleep(delay)
                first = True
                if args.once:
                    break
        except KeyboardInterrupt:
            print(f"\nStopped after {cycles} upload(s)")
        finally:
            os.close(bulk_fd)
            os.close(init_fd)


if __name__ == "__main__":
    main()
