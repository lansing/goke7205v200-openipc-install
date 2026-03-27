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

import os, sys, time, struct, json
import serial, requests

# ── Config ────────────────────────────────────────────────────────────────────
SERIAL_PORT  = "/dev/tty.usbserial-BG01OQ8C"
BAUD         = 115200
HA_URL       = "http://garzas.lan:8123/api"
HA_PLUG      = "switch.path_lights"
CHIP         = "gk7205v200"

CAM_IP       = "192.168.2.10"
MAC_IP       = "192.168.2.50"   # USB Ethernet en8, direct link
NETMASK      = "255.255.255.0"

SCRIPT_DIR   = os.path.dirname(os.path.abspath(__file__))
UBOOT_RAM    = os.path.join(SCRIPT_DIR, "u-boot", f"{CHIP}.bin")
TFTP_FILES = {
    "u-boot/gk7205v200.bin":      ("0x0",      "0x40000"),   # U-Boot (RAM U-Boot flashed to NOR; env at mtd0@0x30000)
    "uImage.gk7205v200":          ("0x50000",  "0x200000"),  # Kernel
    "rootfs.squashfs.gk7205v200": ("0x250000", "0xdb0000"),  # Rootfs
}
LOAD_ADDR    = "0x42000000"
TFTP_ROOT    = "/private/tftpboot"

ACK_TIMEOUT  = 1.0   # seconds per frame ACK
MAX_CHUNK    = 0x400
# ─────────────────────────────────────────────────────────────────────────────

# ── CRC / protocol (same as burn2) ───────────────────────────────────────────
CRCTAB = [
    0x0000,0x1021,0x2042,0x3063,0x4084,0x50a5,0x60c6,0x70e7,
    0x8108,0x9129,0xa14a,0xb16b,0xc18c,0xd1ad,0xe1ce,0xf1ef,
    0x1231,0x0210,0x3273,0x2252,0x52b5,0x4294,0x72f7,0x62d6,
    0x9339,0x8318,0xb37b,0xa35a,0xd3bd,0xc39c,0xf3ff,0xe3de,
    0x2462,0x3443,0x0420,0x1401,0x64e6,0x74c7,0x44a4,0x5485,
    0xa56a,0xb54b,0x8528,0x9509,0xe5ee,0xf5cf,0xc5ac,0xd58d,
    0x3653,0x2672,0x1611,0x0630,0x76d7,0x66f6,0x5695,0x46b4,
    0xb75b,0xa77a,0x9719,0x8738,0xf7df,0xe7fe,0xd79d,0xc7bc,
    0x48c4,0x58e5,0x6886,0x78a7,0x0840,0x1861,0x2802,0x3823,
    0xc9cc,0xd9ed,0xe98e,0xf9af,0x8948,0x9969,0xa90a,0xb92b,
    0x5af5,0x4ad4,0x7ab7,0x6a96,0x1a71,0x0a50,0x3a33,0x2a12,
    0xdbfd,0xcbdc,0xfbbf,0xeb9e,0x9b79,0x8b58,0xbb3b,0xab1a,
    0x6ca6,0x7c87,0x4ce4,0x5cc5,0x2c22,0x3c03,0x0c60,0x1c41,
    0xedae,0xfd8f,0xcdec,0xddcd,0xad2a,0xbd0b,0x8d68,0x9d49,
    0x7e97,0x6eb6,0x5ed5,0x4ef4,0x3e13,0x2e32,0x1e51,0x0e70,
    0xff9f,0xefbe,0xdfdd,0xcffc,0xbf1b,0xaf3a,0x9f59,0x8f78,
    0x9188,0x81a9,0xb1ca,0xa1eb,0xd10c,0xc12d,0xf14e,0xe16f,
    0x1080,0x00a1,0x30c2,0x20e3,0x5004,0x4025,0x7046,0x6067,
    0x83b9,0x9398,0xa3fb,0xb3da,0xc33d,0xd31c,0xe37f,0xf35e,
    0x02b1,0x1290,0x22f3,0x32d2,0x4235,0x5214,0x6277,0x7256,
    0xb5ea,0xa5cb,0x95a8,0x8589,0xf56e,0xe54f,0xd52c,0xc50d,
    0x34e2,0x24c3,0x14a0,0x0481,0x7466,0x6447,0x5424,0x4405,
    0xa7db,0xb7fa,0x8799,0x97b8,0xe75f,0xf77e,0xc71d,0xd73c,
    0x26d3,0x36f2,0x0691,0x16b0,0x6657,0x7676,0x4615,0x5634,
    0xd94c,0xc96d,0xf90e,0xe92f,0x99c8,0x89e9,0xb98a,0xa9ab,
    0x5844,0x4865,0x7806,0x6827,0x18c0,0x08e1,0x3882,0x28a3,
    0xcb7d,0xdb5c,0xeb3f,0xfb1e,0x8bf9,0x9bd8,0xabbb,0xbb9a,
    0x4a75,0x5a54,0x6a37,0x7a16,0x0af1,0x1ad0,0x2ab3,0x3a92,
    0xfd2e,0xed0f,0xdd6c,0xcd4d,0xbdaa,0xad8b,0x9de8,0x8dc9,
    0x7c26,0x6c07,0x5c64,0x4c45,0x3ca2,0x2c83,0x1ce0,0x0cc1,
    0xef1f,0xff3e,0xcf5d,0xdf7c,0xaf9b,0xbfba,0x8fd9,0x9ff8,
    0x6e17,0x7e36,0x4e55,0x5e74,0x2e93,0x3eb2,0x0ed1,0x1ef0,
]

def crc16(data):
    crc = 0
    for b in data:
        crc = ((crc << 8) | b) ^ CRCTAB[(crc >> 8) & 0xff]
    for _ in range(2):
        crc = ((crc << 8) | 0) ^ CRCTAB[(crc >> 8) & 0xff]
    return crc & 0xffff

def with_crc(data):
    c = crc16(data)
    return data + bytes([(c >> 8) & 0xff, c & 0xff])

def head_frame(length, address):
    body = bytes([0xfe, 0x00, 0xff, 0x01]) + struct.pack('>II', length, address)
    return with_crc(body)

def data_frame(seq, payload):
    body = bytes([0xda, seq & 0xff, (~seq) & 0xff]) + payload
    return with_crc(body)

def tail_frame(seq):
    body = bytes([0xed, seq & 0xff, (~seq) & 0xff])
    return with_crc(body)

# ── Serial I/O ────────────────────────────────────────────────────────────────
class Serial:
    PROMPTS = ["goke # ", "GK # "]

    def __init__(self, port, baud=115200):
        self.s = serial.Serial(port, baud,
                               parity=serial.PARITY_NONE,
                               stopbits=serial.STOPBITS_ONE,
                               bytesize=serial.EIGHTBITS,
                               timeout=0.5)

    def close(self): self.s.close()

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
            chunk = data[i*MAX_CHUNK:(i+1)*MAX_CHUNK]
            if not self.send_frame(data_frame(i+1, chunk)):
                raise RuntimeError(f"{label} chunk {i+1}/{total} failed")
            if (i+1) % 30 == 0 or i+1 == total:
                print(f"    {int(100*(i+1)/total)}%", flush=True)
        if not self.send_frame(tail_frame(total+1)):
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
                    self.s.write(b'\xaa')
                    self.s.flush()
                    print(" → boot-mode!", flush=True)
                    return True
            elif b and b[0] != 0x00:
                count = 0
        return False

    def read_until(self, markers, timeout=60, echo=True):
        if isinstance(markers, str): markers = [markers]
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
                text = buf.decode('utf-8', errors='replace')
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
                    sys.stdout.buffer.write(chunk); sys.stdout.flush()
                    drain_deadline = time.time() + 1  # reset on data
            # Flush device-side RX by sending a \n and looking for the prompt
            self.s.flushInput()
            self.s.write(b'\n'); self.s.flush()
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
    requests.post(f"{HA_URL}/services/switch/turn_on",
                  headers=ha_headers(), json={"entity_id": HA_PLUG})

def plug_off():
    requests.post(f"{HA_URL}/services/switch/turn_off",
                  headers=ha_headers(), json={"entity_id": HA_PLUG})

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
    addr0   = int(profile["ADDRESS"][0], 16)
    addr1   = int(profile["ADDRESS"][1], 16)
    addr2   = int(profile["ADDRESS"][2], 16)
    spl_len = int(profile["FILELEN"][1], 16)
    ddrstep = bytes(profile["DDRSTEP0"])

    with open(UBOOT_RAM, "rb") as f:
        uboot_data = f.read()

    print(f"[burn] Uploading {UBOOT_RAM} ({len(uboot_data)} bytes) via UART...", flush=True)

    if not s.wait_bootmode(timeout=60):
        raise RuntimeError("bootROM handshake timed out")

    # DDRSTEP
    print("[burn] DDRSTEP...", end="", flush=True)
    ddrstep_frame = with_crc(bytes([0xda, 1, (~1) & 0xff]) + ddrstep)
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
    s.s.write(b'\x03' * 8)
    s.s.flush()

# ── U-Boot flash sequence ─────────────────────────────────────────────────────
def do_flash(s: Serial):
    # Get a clean prompt
    s.wait_prompt(timeout=30)

    # Network config
    s.cmd(f"setenv ipaddr {CAM_IP}")
    s.cmd(f"setenv serverip {MAC_IP}")
    s.cmd(f"setenv netmask {NETMASK}")

    # Probe and unlock flash
    out = s.cmd("sf probe 0", timeout=15)
    if "probe" not in out.lower() and "flash" not in out.lower() and "spi" not in out.lower():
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
        print(f"\n{'='*60}", flush=True)
        print(f"[flash] {fname}")
        print(f"        offset={offset}  erase={erase_sz}  size={fsize:,}B")
        print(f"{'='*60}", flush=True)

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
    s.cmd('setenv bootargs "mem=39M console=ttyAMA0,115200 panic=20 root=/dev/mtdblock3 rootfstype=squashfs init=/init mtdparts=sfc:256k(boot),64k(env),2048k(kernel),6464k(rootfs),-(rootfs_data) mmz_allocator=gk"')
    s.cmd('setenv bootcmd "sf probe 0; sf read 0x42000000 0x50000 0x200000; bootm 0x42000000"')
    s.cmd('setenv osmem 39M')
    s.cmd('setenv totalmem 64M')
    s.cmd('setenv sensor imx307')
    s.cmd('setenv bootdelay 1')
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
