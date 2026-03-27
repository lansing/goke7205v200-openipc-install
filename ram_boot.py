#!/usr/bin/env python3
"""
ram_boot.py - Inject RAM U-Boot, boot OpenIPC with correct bootargs, run diagnostics.

Use this whenever the camera is unreachable (boot loop, SSH down, etc.).

Steps:
  1. Power-cycle via Home Assistant
  2. Inject RAM U-Boot via bootROM UART protocol
  3. At U-Boot prompt, boot with explicit mem=39M mmz_allocator=gk bootargs
  4. Watch boot, wait for SSH
  5. Run diagnostics: MMZ status, /dev/sys, load_goke patch verification
"""

import os, sys, time, struct, json, subprocess
import serial, requests

SCRIPT_DIR  = os.path.dirname(os.path.abspath(__file__))
SERIAL_PORT = "/dev/tty.usbserial-BG01OQ8C"
BAUD        = 115200
HA_URL      = "http://garzas.lan:8123/api"
HA_PLUG     = "switch.path_lights"
CHIP        = "gk7205v200"
UBOOT_RAM   = os.path.join(SCRIPT_DIR, "u-boot", f"{CHIP}.bin")
CAM_IP      = "192.168.2.10"
SSH_USER    = "root"
SSH_PASS    = "max"

ACK_TIMEOUT = 1.0
MAX_CHUNK   = 0x400

BOOTARGS = (
    "mem=39M console=ttyAMA0,115200 panic=20 "
    "root=/dev/mtdblock3 rootfstype=squashfs init=/init "
    "mtdparts=sfc:256k(boot),64k(env),2048k(kernel),6464k(rootfs),-(rootfs_data) "
    "mmz_allocator=gk"
)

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


class Ser:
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
        for _ in range(retries):
            self.s.flush()
            self.s.write(frame)
            if self.read_ack(timeout=ACK_TIMEOUT):
                return True
        return False

    def send_block(self, data, address, label):
        total = (len(data) + MAX_CHUNK - 1) // MAX_CHUNK
        print(f"  {label}: {len(data)} bytes -> 0x{address:08x}", flush=True)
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
                    print(" -> boot-mode!", flush=True)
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
        print("\n[uboot] Waiting for prompt...", flush=True)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self.read_until(self.PROMPTS, timeout=5, echo=True)
            except TimeoutError:
                continue
            print("\n[uboot] Draining...", flush=True)
            drain_deadline = time.time() + 3
            while time.time() < drain_deadline:
                self.s.timeout = 0.3
                chunk = self.s.read(256)
                if chunk:
                    sys.stdout.buffer.write(chunk); sys.stdout.flush()
                    drain_deadline = time.time() + 1
            self.s.flushInput()
            self.s.write(b'\n'); self.s.flush()
            try:
                return self.read_until(self.PROMPTS, timeout=5, echo=True)
            except TimeoutError:
                pass
        raise TimeoutError("U-Boot prompt not found")

    def cmd(self, command, timeout=30):
        print(f"\n[cmd] {command}", flush=True)
        self.s.write((command + "\n").encode())
        self.s.flush()
        return self.read_until(self.PROMPTS, timeout=timeout, echo=True)

    def drain(self, seconds=1.0):
        deadline = time.time() + seconds
        while time.time() < deadline:
            self.s.timeout = 0.1
            chunk = self.s.read(256)
            if chunk:
                sys.stdout.buffer.write(chunk); sys.stdout.flush()


def ha_headers():
    with open(os.path.join(SCRIPT_DIR, "HA_API_TOKEN")) as f:
        token = f.read().strip()
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

def plug_off():
    requests.post(f"{HA_URL}/services/switch/turn_off",
                  headers=ha_headers(), json={"entity_id": HA_PLUG})

def plug_on():
    requests.post(f"{HA_URL}/services/switch/turn_on",
                  headers=ha_headers(), json={"entity_id": HA_PLUG})


def do_burn(s: Ser):
    with open(os.path.join(SCRIPT_DIR, "profiles", CHIP + ".json")) as f:
        profile = json.load(f)
    addr0   = int(profile["ADDRESS"][0], 16)
    addr1   = int(profile["ADDRESS"][1], 16)
    addr2   = int(profile["ADDRESS"][2], 16)
    spl_len = int(profile["FILELEN"][1], 16)
    ddrstep = bytes(profile["DDRSTEP0"])

    with open(UBOOT_RAM, "rb") as f:
        uboot_data = f.read()

    print(f"[burn] Uploading RAM U-Boot ({len(uboot_data)} bytes)...", flush=True)

    if not s.wait_bootmode(timeout=60):
        raise RuntimeError("bootROM handshake timed out")

    print("[burn] DDRSTEP...", end="", flush=True)
    ddrstep_frame = with_crc(bytes([0xda, 1, (~1) & 0xff]) + ddrstep)
    s.send_frame(head_frame(64, addr0))
    s.send_frame(ddrstep_frame)
    s.send_frame(tail_frame(2))
    print(" OK", flush=True)

    print("[burn] SPL...", flush=True)
    s.send_block(uboot_data[:spl_len], addr1, "SPL")
    print("[burn] U-Boot...", flush=True)
    s.send_block(uboot_data, addr2, "U-Boot")
    print("[burn] Upload complete!", flush=True)

    s.s.write(b'\x03' * 8)
    s.s.flush()


def ssh(cmd_str, timeout=20):
    result = subprocess.run(
        ["sshpass", "-p", SSH_PASS,
         "ssh", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
         "-o", f"ConnectTimeout={timeout}", f"{SSH_USER}@{CAM_IP}", cmd_str],
        capture_output=True, text=True, timeout=timeout + 10
    )
    return result.returncode == 0, result.stdout + result.stderr


def wait_for_ssh(max_wait=180):
    print(f"\n[ssh] Waiting for SSH (up to {max_wait}s)...", flush=True)
    deadline = time.time() + max_wait
    attempt = 0
    while time.time() < deadline:
        attempt += 1
        ok, out = ssh("echo SSH_OK", timeout=10)
        if ok and "SSH_OK" in out:
            print(f"[ssh] Connected on attempt {attempt}", flush=True)
            return True
        print(f"  attempt {attempt}: {out.strip()[:60]!r}", flush=True)
        time.sleep(10)
    return False


FIX_PERMS_CMD = "chmod 755 /usr/bin/load_goke /etc/init.d/S70vendor"

DIAG_CMD = r"""
echo '=== CMDLINE ==='
cat /proc/cmdline
echo '=== MMZ DMESG ==='
dmesg | grep -E 'Add MMZ|MMZ failed|osal.*init|mmz_start' | head -10
echo '=== LSMOD ==='
lsmod | grep -v '^vfat\|^fat\|^Module'
echo '=== DEV SYS ==='
ls /dev/sys 2>/dev/null && echo 'EXISTS' || echo 'MISSING'
echo '=== LOAD_GOKE OSMEM LINE ==='
sed -n '18p' /usr/bin/load_goke
echo '=== FW_ENV_CONFIG ==='
cat /etc/fw_env.config
echo '=== FW_PRINTENV ==='
fw_printenv osmem sensor totalmem 2>&1
"""


def run_diagnostics():
    print("\n[diag] Running diagnostics over SSH...", flush=True)
    ok, out = ssh(DIAG_CMD, timeout=30)
    print(out)
    return ok, out


def apply_fixes(out):
    fixes_needed = []

    if "os_mem_size=39" not in out:
        fixes_needed.append("load_goke osmem patch missing")

    if "MISSING" in out.split("=== DEV SYS ===")[-1]:
        fixes_needed.append("/dev/sys missing")

    if "Add MMZ failed" in out or "MMZ failed" in out:
        fixes_needed.append("MMZ still failing")

    if not fixes_needed:
        print("\n[OK] All checks passed!", flush=True)
        return True

    print(f"\n[fix] Issues found: {fixes_needed}", flush=True)

    # Re-apply os_mem_size patch if needed
    if "load_goke osmem patch missing" in fixes_needed:
        print("[fix] Re-patching load_goke os_mem_size...", flush=True)
        ok, _ = ssh("sed -i 's/^os_mem_size=.*/os_mem_size=39/' /usr/bin/load_goke", timeout=15)
        print(f"  -> {'OK' if ok else 'FAILED'}", flush=True)

    # Reload modules if /dev/sys missing
    if "/dev/sys missing" in fixes_needed or "MMZ still failing" in fixes_needed:
        print("[fix] Reloading Goke MPP modules...", flush=True)
        reload_cmd = (
            "load_goke -r 2>/dev/null; sleep 2; "
            "load_goke -i -sensor imx307 2>&1 | tail -10; "
            "ls /dev/sys 2>/dev/null && echo 'DEV_SYS OK' || echo 'DEV_SYS STILL MISSING'"
        )
        ok, out2 = ssh(reload_cmd, timeout=60)
        print(out2, flush=True)
        return "DEV_SYS OK" in out2

    return False


def main():
    print("=" * 60)
    print("  ram_boot.py — RAM U-Boot injection + diagnostics")
    print("=" * 60)

    if not os.path.exists(UBOOT_RAM):
        sys.exit(f"ERROR: RAM U-Boot not found: {UBOOT_RAM}")

    print("\n[HA] Power cycling camera...", flush=True)
    plug_off()
    time.sleep(3)
    plug_on()
    time.sleep(0.5)

    s = Ser(SERIAL_PORT, BAUD)
    try:
        do_burn(s)
        s.wait_prompt(timeout=45)

        print(f"\n[uboot] Setting bootargs: {BOOTARGS}", flush=True)
        s.cmd(f'setenv bootargs "{BOOTARGS}"')
        s.cmd("sf probe 0")
        s.cmd("sf read 0x42000000 0x50000 0x200000", timeout=30)

        print("\n[uboot] Booting kernel...", flush=True)
        s.s.write(b"bootm 0x42000000\n")
        s.s.flush()

        # Watch boot output for up to 90 seconds
        print("[boot] Watching boot output (90s)...\n", flush=True)
        boot_deadline = time.time() + 90
        while time.time() < boot_deadline:
            s.s.timeout = 0.3
            chunk = s.s.read(256)
            if chunk:
                sys.stdout.buffer.write(chunk)
                sys.stdout.flush()
                text = chunk.decode('utf-8', errors='replace')
                if "Starting dropbear" in text or "login:" in text:
                    print("\n[boot] System is up!", flush=True)
                    break

    finally:
        s.close()

    if not wait_for_ssh(max_wait=120):
        print("\n[ERROR] SSH never came up. Check UART output above for clues.", flush=True)
        sys.exit(1)

    # sed -i on overlayfs can strip execute bits — fix proactively
    ssh(FIX_PERMS_CMD)

    ok, diag_out = run_diagnostics()
    all_good = apply_fixes(diag_out)

    if all_good:
        print("\n[SUCCESS] Camera is healthy.", flush=True)
        print(f"  SSH: ssh root@{CAM_IP}  (password: {SSH_PASS})", flush=True)
    else:
        print("\n[WARN] Some issues remain. Check diagnostics above.", flush=True)


if __name__ == "__main__":
    main()
