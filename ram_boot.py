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

import json
import os
import struct
import subprocess
import sys
import time

import requests
import serial

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
SERIAL_PORT = "/dev/tty.usbserial-BG01OQ8C"
BAUD = 115200
HA_URL = "http://garzas.lan:8123/api"
HA_PLUG = "switch.misc_plug_2"
CHIP = "gk7205v200"
UBOOT_RAM = os.path.join(SCRIPT_DIR, "u-boot", f"{CHIP}.bin")
CAM_IP = "192.168.2.10"
SSH_USER = "root"
SSH_PASS = "max"

ACK_TIMEOUT = 1.0
MAX_CHUNK = 0x400

BOOTARGS = (
    "mem=39M console=ttyAMA0,115200 panic=20 "
    "root=/dev/mtdblock3 rootfstype=squashfs init=/init "
    "mtdparts=sfc:256k(boot),64k(env),2048k(kernel),6464k(rootfs),-(rootfs_data) "
    "mmz_allocator=gk"
)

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


class Ser:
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
                    print(" -> boot-mode!", flush=True)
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
                    sys.stdout.buffer.write(chunk)
                    sys.stdout.flush()
                    drain_deadline = time.time() + 1
            self.s.flushInput()
            self.s.write(b"\n")
            self.s.flush()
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
                sys.stdout.buffer.write(chunk)
                sys.stdout.flush()


def ha_headers():
    with open(os.path.join(SCRIPT_DIR, "HA_API_TOKEN")) as f:
        token = f.read().strip()
    return {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}


def plug_off():
    try:
        resp = requests.post(
            f"{HA_URL}/services/switch/turn_off",
            headers=ha_headers(),
            json={"entity_id": HA_PLUG},
            timeout=10,
        )
        if resp.status_code == 200:
            return True
        else:
            print(f"[HA] plug_off failed: {resp.status_code} {resp.text}")
            return False
    except Exception as e:
        print(f"[HA] plug_off error: {e}")
        return False


def plug_on():
    try:
        resp = requests.post(
            f"{HA_URL}/services/switch/turn_on",
            headers=ha_headers(),
            json={"entity_id": HA_PLUG},
            timeout=10,
        )
        if resp.status_code == 200:
            return True
        else:
            print(f"[HA] plug_on failed: {resp.status_code} {resp.text}")
            return False
    except Exception as e:
        print(f"[HA] plug_on error: {e}")
        return False


def do_burn(s: Ser):
    with open(os.path.join(SCRIPT_DIR, "profiles", CHIP + ".json")) as f:
        profile = json.load(f)
    addr0 = int(profile["ADDRESS"][0], 16)
    addr1 = int(profile["ADDRESS"][1], 16)
    addr2 = int(profile["ADDRESS"][2], 16)
    spl_len = int(profile["FILELEN"][1], 16)
    ddrstep = bytes(profile["DDRSTEP0"])

    with open(UBOOT_RAM, "rb") as f:
        uboot_data = f.read()

    print(f"[burn] Uploading RAM U-Boot ({len(uboot_data)} bytes)...", flush=True)

    if not s.wait_bootmode(timeout=60):
        raise RuntimeError("bootROM handshake timed out")

    print("[burn] DDRSTEP...", end="", flush=True)
    ddrstep_frame = with_crc(bytes([0xDA, 1, (~1) & 0xFF]) + ddrstep)
    s.send_frame(head_frame(64, addr0))
    s.send_frame(ddrstep_frame)
    s.send_frame(tail_frame(2))
    print(" OK", flush=True)

    print("[burn] SPL...", flush=True)
    s.send_block(uboot_data[:spl_len], addr1, "SPL")
    print("[burn] U-Boot...", flush=True)
    s.send_block(uboot_data, addr2, "U-Boot")
    print("[burn] Upload complete!", flush=True)

    s.s.write(b"\x03" * 8)
    s.s.flush()


def ssh(cmd_str, timeout=20):
    result = subprocess.run(
        [
            "sshpass",
            "-p",
            SSH_PASS,
            "ssh",
            "-o",
            "StrictHostKeyChecking=no",
            "-o",
            "UserKnownHostsFile=/dev/null",
            "-o",
            f"ConnectTimeout={timeout}",
            f"{SSH_USER}@{CAM_IP}",
            cmd_str,
        ],
        capture_output=True,
        text=True,
        timeout=timeout + 10,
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
        ok, _ = ssh(
            "sed -i 's/^os_mem_size=.*/os_mem_size=39/' /usr/bin/load_goke", timeout=15
        )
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
                text = chunk.decode("utf-8", errors="replace")
                if "Starting dropbear" in text or "login:" in text:
                    print("\n[boot] System is up!", flush=True)
                    break

    finally:
        s.close()

    if not wait_for_ssh(max_wait=120):
        print(
            "\n[ERROR] SSH never came up. Check UART output above for clues.",
            flush=True,
        )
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
