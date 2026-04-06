#!/usr/bin/env python3
"""
flash_openipc.py - Full OpenIPC flashing script for GK7205v200/v210.

1. Power-cycles camera via Home Assistant
2. Uploads U-Boot via bootROM UART protocol (burn2 engine, macOS-fixed)
3. Catches U-Boot prompt, unlocks NOR flash
4. TFTP-downloads and flashes: u-boot, kernel, rootfs
5. Sets boot env and reboots into OpenIPC

Flash layout (16MB NOR):
  0x000000 - 0x03FFFF  boot/u-boot  (256 KB)
  0x040000 - 0x04FFFF  env          (64 KB)
  0x050000 - 0x24FFFF  kernel       (2 MB)
  0x250000 - 0xFFFFFF  rootfs       (~14 MB)
"""

import json
import os
import struct
import sys
import time

import requests
import serial

# ── Config ────────────────────────────────────────────────────────────────────
SERIAL_PORT = "/dev/tty.usbserial-BG01OQ8C"
BAUD = 115200
HA_URL = "http://garzas.lan:8123/api"
HA_PLUG = "switch.misc_plug_2"
CHIP = "gk7205v200"

CAM_IP = "192.168.2.10"
MAC_IP = "192.168.2.50"  # USB Ethernet en8, direct link
NETMASK = "255.255.255.0"

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
UBOOT_RAM = os.path.join(SCRIPT_DIR, "u-boot", f"{CHIP}.bin")
TFTP_FILES = {
    "u-boot/gk7205v200.bin": (
        "0x0",
        "0x40000",
    ),  # U-Boot (RAM U-Boot flashed to NOR; env at mtd0@0x30000)
    "uImage.gk7205v200": ("0x50000", "0x200000"),  # Kernel
    "rootfs.squashfs.gk7205v200": ("0x250000", "0xdb0000"),  # Rootfs
}
LOAD_ADDR = "0x42000000"
TFTP_ROOT = "/private/tftpboot"

ACK_TIMEOUT = 1.0  # seconds per frame ACK
MAX_CHUNK = 0x400
# ─────────────────────────────────────────────────────────────────────────────

# ── CRC / protocol (same as burn2) ───────────────────────────────────────────
CRCTAB = [
    0x0000,
    0x1021,
    0x2042,
    0x3063,
    0x4084,
    0x50A5,
    0x60C6,
    0x70E7,
    0x8108,
    0x9129,
    0xA14A,
    0xB16B,
    0xC18C,
    0xD1AD,
    0xE1CE,
    0xF1EF,
    0x1231,
    0x0210,
    0x3273,
    0x2252,
    0x52B5,
    0x4294,
    0x72F7,
    0x62D6,
    0x9339,
    0x8318,
    0xB37B,
    0xA35A,
    0xD3BD,
    0xC39C,
    0xF3FF,
    0xE3DE,
    0x2462,
    0x3443,
    0x0420,
    0x1401,
    0x64E6,
    0x74C7,
    0x44A4,
    0x5485,
    0xA56A,
    0xB54B,
    0x8528,
    0x9509,
    0xE5EE,
    0xF5CF,
    0xC5AC,
    0xD58D,
    0x3653,
    0x2672,
    0x1611,
    0x0630,
    0x76D7,
    0x66F6,
    0x5695,
    0x46B4,
    0xB75B,
    0xA77A,
    0x9719,
    0x8738,
    0xF7DF,
    0xE7FE,
    0xD79D,
    0xC7BC,
    0x48C4,
    0x58E5,
    0x6886,
    0x78A7,
    0x0840,
    0x1861,
    0x2802,
    0x3823,
    0xC9CC,
    0xD9ED,
    0xE98E,
    0xF9AF,
    0x8948,
    0x9969,
    0xA90A,
    0xB92B,
    0x5AF5,
    0x4AD4,
    0x7AB7,
    0x6A96,
    0x1A71,
    0x0A50,
    0x3A33,
    0x2A12,
    0xDBFD,
    0xCBDC,
    0xFBBF,
    0xEB9E,
    0x9B79,
    0x8B58,
    0xBB3B,
    0xAB1A,
    0x6CA6,
    0x7C87,
    0x4CE4,
    0x5CC5,
    0x2C22,
    0x3C03,
    0x0C60,
    0x1C41,
    0xEDAE,
    0xFD8F,
    0xCDEC,
    0xDDCD,
    0xAD2A,
    0xBD0B,
    0x8D68,
    0x9D49,
    0x7E97,
    0x6EB6,
    0x5ED5,
    0x4EF4,
    0x3E13,
    0x2E32,
    0x1E51,
    0x0E70,
    0xFF9F,
    0xEFBE,
    0xDFDD,
    0xCFFC,
    0xBF1B,
    0xAF3A,
    0x9F59,
    0x8F78,
    0x9188,
    0x81A9,
    0xB1CA,
    0xA1EB,
    0xD10C,
    0xC12D,
    0xF14E,
    0xE16F,
    0x1080,
    0x00A1,
    0x30C2,
    0x20E3,
    0x5004,
    0x4025,
    0x7046,
    0x6067,
    0x83B9,
    0x9398,
    0xA3FB,
    0xB3DA,
    0xC33D,
    0xD31C,
    0xE37F,
    0xF35E,
    0x02B1,
    0x1290,
    0x22F3,
    0x32D2,
    0x4235,
    0x5214,
    0x6277,
    0x7256,
    0xB5EA,
    0xA5CB,
    0x95A8,
    0x8589,
    0xF56E,
    0xE54F,
    0xD52C,
    0xC50D,
    0x34E2,
    0x24C3,
    0x14A0,
    0x0481,
    0x7466,
    0x6447,
    0x5424,
    0x4405,
    0xA7DB,
    0xB7FA,
    0x8799,
    0x97B8,
    0xE75F,
    0xF77E,
    0xC71D,
    0xD73C,
    0x26D3,
    0x36F2,
    0x0691,
    0x16B0,
    0x6657,
    0x7676,
    0x4615,
    0x5634,
    0xD94C,
    0xC96D,
    0xF90E,
    0xE92F,
    0x99C8,
    0x89E9,
    0xB98A,
    0xA9AB,
    0x5844,
    0x4865,
    0x7806,
    0x6827,
    0x18C0,
    0x08E1,
    0x3882,
    0x28A3,
    0xCB7D,
    0xDB5C,
    0xEB3F,
    0xFB1E,
    0x8BF9,
    0x9BD8,
    0xABBB,
    0xBB9A,
    0x4A75,
    0x5A54,
    0x6A37,
    0x7A16,
    0x0AF1,
    0x1AD0,
    0x2AB3,
    0x3A92,
    0xFD2E,
    0xED0F,
    0xDD6C,
    0xCD4D,
    0xBDAA,
    0xAD8B,
    0x9DE8,
    0x8DC9,
    0x7C26,
    0x6C07,
    0x5C64,
    0x4C45,
    0x3CA2,
    0x2C83,
    0x1CE0,
    0x0CC1,
    0xEF1F,
    0xFF3E,
    0xCF5D,
    0xDF7C,
    0xAF9B,
    0xBFBA,
    0x8FD9,
    0x9FF8,
    0x6E17,
    0x7E36,
    0x4E55,
    0x5E74,
    0x2E93,
    0x3EB2,
    0x0ED1,
    0x1EF0,
]


def crc16(data):
    crc = 0
    for b in data:
        crc = ((crc << 8) | b) ^ CRCTAB[(crc >> 8) & 0xFF]
    for _ in range(2):
        crc = ((crc << 8) | 0) ^ CRCTAB[(crc >> 8) & 0xFF]
    return crc & 0xFFFF


def with_crc(data):
    c = crc16(data)
    return data + bytes([(c >> 8) & 0xFF, c & 0xFF])


def head_frame(length, address):
    body = bytes([0xFE, 0x00, 0xFF, 0x01]) + struct.pack(">II", length, address)
    return with_crc(body)


def data_frame(seq, payload):
    body = bytes([0xDA, seq & 0xFF, (~seq) & 0xFF]) + payload
    return with_crc(body)


def tail_frame(seq):
    body = bytes([0xED, seq & 0xFF, (~seq) & 0xFF])
    return with_crc(body)


# ── Serial I/O ────────────────────────────────────────────────────────────────
class Serial:
    PROMPTS = ["goke # ", "GK # "]

    def __init__(self, port, baud=115200):
        self.s = serial.Serial(
            port,
            baud,
            parity=serial.PARITY_NONE,
            stopbits=serial.STOPBITS_ONE,
            bytesize=serial.EIGHTBITS,
            timeout=0.5,
        )

    def close(self):
        self.s.close()

    def read_ack(self, timeout=1.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.s.timeout = max(0.01, deadline - time.time())
            b = self.s.read(1)
            if b and b[0] == 0xAA:
                return True
        return False

    def send_frame(self, frame, retries=32):
        for attempt in range(retries):
            self.s.flush()
            self.s.write(frame)
            if self.read_ack(timeout=ACK_TIMEOUT):
                return True
        return False

    def send_block(self, data, address, label):
        total = (len(data) + MAX_CHUNK - 1) // MAX_CHUNK
        print(f"  {label}: {len(data)} bytes → 0x{address:08x}", flush=True)
        if not self.send_frame(head_frame(len(data), address)):
            raise RuntimeError(f"{label} HEAD frame failed")
        for i in range(total):
            chunk = data[i * MAX_CHUNK : (i + 1) * MAX_CHUNK]
            if not self.send_frame(data_frame(i + 1, chunk)):
                raise RuntimeError(f"{label} chunk {i + 1}/{total} failed")
            if (i + 1) % 30 == 0 or i + 1 == total:
                print(f"    {int(100 * (i + 1) / total)}%", flush=True)
        if not self.send_frame(tail_frame(total + 1)):
            raise RuntimeError(f"{label} TAIL frame failed")

    def wait_bootmode(self, timeout=60):
        print("[boot] Waiting for bootROM handshake...", flush=True)
        self.s.timeout = 0.1
        count = 0
        deadline = time.time() + timeout
        while time.time() < deadline:
            b = self.s.read(1)
            if b and b[0] == 0x20:
                count += 1
                if count >= 5:
                    self.s.flush()
                    self.s.write(b"\xaa")
                    self.s.flush()
                    print(" → boot-mode!", flush=True)
                    return True
            elif b and b[0] != 0x00:
                count = 0
        return False

    def read_until(self, markers, timeout=60, echo=True):
        if isinstance(markers, str):
            markers = [markers]
        buf = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            self.s.timeout = max(0.1, deadline - time.time())
            chunk = self.s.read(256)
            if chunk:
                buf += chunk
                if echo:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                text = buf.decode("utf-8", errors="replace")
                for m in markers:
                    if m in text:
                        return text
        raise TimeoutError(f"Timed out waiting for {markers!r}")

    def wait_prompt(self, timeout=60):
        """Wait for U-Boot prompt, then drain any leftover junk before returning."""
        print("\n[uboot] Waiting for prompt...", flush=True)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self.read_until(self.PROMPTS, timeout=5, echo=True)
            except TimeoutError:
                continue

            # Found at least one prompt. Keep draining until silent for 1 second,
            # then send one \n and confirm a clean prompt.
            print("\n[uboot] Draining leftover echoes...", flush=True)
            drain_deadline = time.time() + 5
            while time.time() < drain_deadline:
                self.s.timeout = 0.3
                chunk = self.s.read(256)
                if chunk:
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                    drain_deadline = time.time() + 1  # reset on data
            # Flush device-side RX by sending a \n and looking for the prompt
            self.s.flushInput()
            self.s.write(b"\n")
            self.s.flush()
            try:
                return self.read_until(self.PROMPTS, timeout=5, echo=True)
            except TimeoutError:
                pass  # retry outer loop
        raise TimeoutError("U-Boot prompt not found")

    def cmd(self, command, expect=None, timeout=60, echo=True):
        markers = [expect] if expect else self.PROMPTS
        print(f"\n[cmd] {command}", flush=True)
        self.s.write((command + "\n").encode())
        self.s.flush()
        return self.read_until(markers, timeout=timeout, echo=echo)


# ── HA helpers ────────────────────────────────────────────────────────────────
def ha_headers():
    with open(os.path.join(SCRIPT_DIR, "HA_API_TOKEN")) as f:
        token = f.read().strip()
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def plug_on():
    requests.post(
        f"{HA_URL}/services/switch/turn_on",
        headers=ha_headers(),
        json={"entity_id": HA_PLUG},
    )


def plug_off():
    requests.post(
        f"{HA_URL}/services/switch/turn_off",
        headers=ha_headers(),
        json={"entity_id": HA_PLUG},
    )


# ── TFTP check ────────────────────────────────────────────────────────────────
def check_tftp():
    import socket as _s

    for name in TFTP_FILES:
        if not os.path.exists(os.path.join(TFTP_ROOT, name)):
            sys.exit(f"ERROR: {name} not in {TFTP_ROOT}. Run: sudo bash setup_tftp.sh")
    # Quick UDP probe
    try:
        s = _s.socket(_s.AF_INET, _s.SOCK_DGRAM)
        s.settimeout(3)
        fname = list(TFTP_FILES.keys())[0].encode()
        s.sendto(b"\x00\x01" + fname + b"\x00octet\x00", ("127.0.0.1", 69))
        d, _ = s.recvfrom(516)
        s.close()
        assert d[:2] == b"\x00\x03"
    except Exception as e:
        sys.exit(f"ERROR: TFTP probe failed ({e}). Run: sudo bash setup_tftp.sh")
    print(f"[tftp] Server OK, files verified in {TFTP_ROOT}")


# ── Burn sequence ─────────────────────────────────────────────────────────────
def do_burn(s: Serial):
    with open(os.path.join(SCRIPT_DIR, "profiles", CHIP + ".json")) as f:
        profile = json.load(f)
    addr0 = int(profile["ADDRESS"][0], 16)
    addr1 = int(profile["ADDRESS"][1], 16)
    addr2 = int(profile["ADDRESS"][2], 16)
    spl_len = int(profile["FILELEN"][1], 16)
    ddrstep = bytes(profile["DDRSTEP0"])

    with open(UBOOT_RAM, "rb") as f:
        uboot_data = f.read()

    print(
        f"[burn] Uploading {UBOOT_RAM} ({len(uboot_data)} bytes) via UART...",
        flush=True,
    )

    if not s.wait_bootmode(timeout=60):
        raise RuntimeError("bootROM handshake timed out")

    # DDRSTEP
    print("[burn] DDRSTEP...", end="", flush=True)
    ddrstep_frame = with_crc(bytes([0xDA, 1, (~1) & 0xFF]) + ddrstep)
    s.send_frame(head_frame(64, addr0))
    s.send_frame(ddrstep_frame)
    s.send_frame(tail_frame(2))
    print(" OK", flush=True)

    # SPL
    print("[burn] SPL...", flush=True)
    s.send_block(uboot_data[:spl_len], addr1, "SPL")
    print("[burn] SPL OK — DDR initializing", flush=True)

    # U-Boot
    print("[burn] U-Boot...", flush=True)
    s.send_block(uboot_data, addr2, "U-Boot")
    print("[burn] U-Boot upload complete!", flush=True)

    # Send a small burst of Ctrl-C immediately after upload.
    # Just enough to interrupt autoboot without flooding the UART buffer.
    # U-Boot checks for a keypress during autoboot; even delay=0 checks once.
    # ~8 bytes is plenty — too many causes INTERRUPT echoes per byte.
    print("[burn] Sending Ctrl-C burst...", flush=True)
    s.s.write(b"\x03" * 8)
    s.s.flush()


# ── U-Boot flash sequence ─────────────────────────────────────────────────────
def do_flash(s: Serial):
    # Get a clean prompt
    s.wait_prompt(timeout=30)

    # Network config
    s.cmd(f"setenv ipaddr {CAM_IP}")
    s.cmd(f"setenv serverip {MAC_IP}")
    s.cmd(f"setenv netmask {NETMASK}")
    s.cmd("setenv netretry yes")  # retry TFTP on timeout (critical for large rootfs)

    # Probe and unlock flash
    out = s.cmd("sf probe 0", timeout=15)
    if (
        "probe" not in out.lower()
        and "flash" not in out.lower()
        and "spi" not in out.lower()
    ):
        raise RuntimeError(f"sf probe gave unexpected output: {out[-200:]!r}")
    print("[flash] Flash probed OK", flush=True)

    out = s.cmd("sf lock 0", timeout=10)
    print(f"[flash] sf lock 0: {out.strip()[-80:]}", flush=True)

    # Test network
    print(f"[flash] Testing network to {MAC_IP}...", flush=True)
    try:
        s.cmd(f"ping {MAC_IP}", timeout=15)
        print("[flash] Network OK", flush=True)
    except TimeoutError:
        print("[flash] Ping timed out — trying TFTP anyway", flush=True)

    # Flash each component
    for fname, (offset, erase_sz) in TFTP_FILES.items():
        fsize = os.path.getsize(os.path.join(SCRIPT_DIR, fname))
        print(f"\n{'=' * 60}", flush=True)
        print(f"[flash] {fname}")
        print(f"        offset={offset}  erase={erase_sz}  size={fsize:,}B")
        print(f"{'=' * 60}", flush=True)

        # TFTP download
        out = s.cmd(f"tftpboot {LOAD_ADDR} {fname}", timeout=120)
        if "Bytes transferred" not in out:
            raise RuntimeError(f"TFTP failed for {fname}")

        # Erase  (prints "100% complete." not "OK" on this U-Boot)
        out = s.cmd(f"sf erase {offset} {erase_sz}", timeout=180)
        if "complete" not in out.lower() and "ok" not in out.lower():
            raise RuntimeError(f"sf erase failed for {fname}\nOutput: {out[-300:]!r}")

        # Write  (prints "Written: OK" or similar)
        out = s.cmd(f"sf write {LOAD_ADDR} {offset} ${{filesize}}", timeout=120)
        if "ok" not in out.lower() and "written" not in out.lower():
            raise RuntimeError(f"sf write failed for {fname}\nOutput: {out[-300:]!r}")

        print(f"[flash] {fname} — done!", flush=True)

    # Set OpenIPC boot environment
    # CRITICAL: mem=39M (not 64M) — gives Linux 39MB, MMZ gets remaining 25MB (0x42700000+)
    # mmz_allocator=gk required or Goke MPP modules fail to init
    print("\n[flash] Writing boot environment...", flush=True)
    s.cmd(
        'setenv bootargs "mem=39M console=ttyAMA0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init mtdparts=sfc:256k(boot),64k(env),2048k(kernel),6464k(rootfs),-(rootfs_data) mmz_allocator=gk"'
    )
    s.cmd(
        'setenv bootcmd "sf probe 0; sf read 0x42000000 0x50000 0x200000; bootm 0x42000000"'
    )
    s.cmd("setenv osmem 39M")
    s.cmd("setenv totalmem 64M")
    s.cmd("setenv sensor imx307")
    s.cmd("setenv bootdelay 1")
    s.cmd("saveenv", timeout=30)

    print("\n[flash] ALL DONE — rebooting into OpenIPC...", flush=True)
    s.s.write(b"reset\n")


# ── Main ──────────────────────────────────────────────────────────────────────
def main():
    print("=" * 60)
    print("  OpenIPC Flash — GK7205v200/v210 + Sony IM307")
    print("=" * 60)

    # Pre-checks
    for f in list(TFTP_FILES.keys()) + [UBOOT_RAM]:
        path = os.path.join(SCRIPT_DIR, f) if not os.path.isabs(f) else f
        if not os.path.exists(path):
            sys.exit(f"ERROR: missing file: {path}")
    check_tftp()

    # Power cycle
    print("\n[HA] Power cycling camera...", flush=True)
    plug_off()
    time.sleep(3)
    plug_on()
    time.sleep(0.5)

    s = Serial(SERIAL_PORT, BAUD)
    try:
        do_burn(s)
        do_flash(s)
    except Exception as e:
        print(f"\n[ERROR] {e}", flush=True)
        sys.exit(1)
    finally:
        s.close()

    print("\n[DONE] OpenIPC installed!")
    print(f"       Camera will reboot. First boot ~30-60s.")
    print(f"       SSH: root@{CAM_IP}  password: 12345")


if __name__ == "__main__":
    main()
