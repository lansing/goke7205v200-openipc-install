# GK7205V200 OpenIPC Install

End-to-end guide for flashing and configuring OpenIPC on a GK7205V200-based IP camera (Sony imx307 sensor, 16MB NOR flash).

## Tested Hardware

This guide was developed and tested on an **XMEye 3MP camera** (actual sensor: Sony imx307, 2MP/1080p) purchased from AliExpress in March 2026:
[https://www.aliexpress.us/item/3256805893903370.html](https://www.aliexpress.us/item/3256805893903370.html)

Select the **3MP** variant on that listing. The sensor is marketed as 3MP but is in fact a 1080p imx307.

---

## Prerequisites

### Hardware
- **UART adapter** connected to the camera's serial header at 115200 baud. On macOS this shows up as `/dev/tty.usbserial-XXXXXXXX`. You need this for the initial flash — there is no other way in.

  **UART wiring** — on the camera's serial header, from the inside of the board towards the edge, the pins are: **RX, TX, GND**. Connect to your UART adapter accordingly (RX→TX, TX→RX, GND→GND). Connecting GND via a standoff pad rather than the header pin is easier and equally reliable.

  ⚠️ **TX must be connected.** If only RX is wired (no TX from host), the port opens but you see zero bytes — boot output is silent, bootROM handshakes never register. Verify bidirectional communication before attempting flash.

  ![UART wiring](uart-wiring.jpg)
- **Smart switch** (e.g. TP-Link Kasa, Home Assistant-controlled) to power cycle the camera programmatically. The flash script relies on scripted power cycles.
- **Direct ethernet connection** from your Mac to the camera. Use a USB-C ethernet adapter. Do NOT put this on your main network — the camera's factory firmware may have unknown behavior.
- **macOS Internet Sharing** enabled on the direct ethernet interface (bridge100). This gives the camera DHCP via 192.168.2.x and routes it to the internet. Go to System Settings → Sharing → Internet Sharing → share your WiFi connection to the USB ethernet adapter.

### Software
```bash
cd ~/Code/goke7205v200-openipc-install
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Home Assistant Smart Plug
The scripts use the HA API to power cycle the camera. Put your token in `HA_API_TOKEN` (no newline):
```bash
echo -n "your_long_lived_access_token" > HA_API_TOKEN
```
Update `HA_URL` and `HA_PLUG` in `flash_openipc.py` and `ram_boot.py` to match your setup.

### UART Port
Update `SERIAL_PORT` in both scripts to match your adapter's device path.

### TFTP Server (macOS built-in)
Run once with sudo to enable macOS's built-in tftpd and copy images:
```bash
sudo bash setup_tftp.sh
```
This copies the kernel and rootfs images to `/private/tftpboot/` and starts the TFTP daemon.

---

## The Process

### Overview
```
Factory firmware
    → bootROM UART injection (bypass factory U-Boot)
    → RAM U-Boot prompt
    → TFTP flash: U-Boot + kernel + rootfs to NOR
    → Reboot into OpenIPC
    → SSH configuration
    → Cold boot verification
```

### Step 1 — Connect UART and power on
Connect your UART adapter to the camera's serial header. Open a terminal monitor (e.g. `screen /dev/tty.usbserial-XXXXXXXX 115200`) to observe boot output. You'll see factory firmware booting — that's expected.

### Step 2 — Flash OpenIPC
With the camera powered on and UART connected:
```bash
source venv/bin/activate
python3 flash_openipc.py
```

This script:
1. Power-cycles the camera via Home Assistant
2. Catches the bootROM's serial handshake (0x20 bytes) before factory U-Boot loads — this is the "burn" protocol window, only open for ~1 second after power-on
3. Uploads the RAM U-Boot binary into DRAM via the bootROM protocol (DDRSTEP → SPL → U-Boot frames with CRC16)
4. Catches the U-Boot prompt and configures networking
5. TFTP-downloads and flashes to NOR: U-Boot → kernel → rootfs
6. Writes the correct boot environment and reboots

**Pitfall — timing:** The bootROM window is narrow. If the script misses it, it retries by power-cycling again automatically.

**Pitfall — TFTP:** The Mac's IP must be `192.168.2.50` (or update `MAC_IP` in the script). Verify with `ifconfig bridge100`. If the loading progress shows `T T T T` (timeout/retry), the large rootfs transfer is failing over macOS tftpd. The `flash_openipc.py` script now sets `setenv netretry yes` automatically, which makes U-Boot retry failed TFTP blocks.

**Pitfall — U-Boot:** We flash `u-boot/gk7205v200.bin` (the RAM U-Boot binary) directly to NOR. Do NOT substitute `u-boot-gk7205v200-universal.bin` — it has no UART console output and silently hangs after every cold boot.

### Step 3 — First boot into OpenIPC
After flashing, the camera reboots into OpenIPC. Watch UART output — you should see:
```
System startup
Uncompress Ok!
U-Boot 2016.11-gcf29676-dirty ...
```
followed by kernel boot and:
```
Starting dropbear: OK
Loading vendor modules...
mmz_start: 0x42700000, mmz_size: 25M
```

**Milestone:** Camera is reachable via SSH. Find its IP with `arp -a` or check your DHCP leases. The fixed MAC `00:00:23:34:45:66` should consistently get the same IP.

```bash
ssh root@192.168.2.15   # password: 12345
```

### Step 4 — Fix load_goke (critical)
The Goke MPP memory map requires `os_mem_size=39`. Check and fix:
```bash
sed -n '18p' /usr/bin/load_goke
# Should print: os_mem_size=39
# If it shows os_mem_size=32 or an awk command:
sed -i 's/^os_mem_size=.*/os_mem_size=39/' /usr/bin/load_goke
chmod 755 /usr/bin/load_goke
```

**Why:** `load_goke` computes `mmz_start = mem_start + os_mem_size`. With `os_mem_size=32`, mmz_start=0x42000000 which overlaps Linux memory → `Add MMZ failed` → `/dev/sys` never created → majestic fails with "Cannot start SDK".

**Pitfall — overlayfs:** `sed -i` on overlayfs creates a new inode that loses execute permission. Always run `chmod 755` after.

### Step 5 — Fix fw_env.config
```bash
echo -e "/dev/mtd0\t0x30000\t0x10000\t0x10000" > /etc/fw_env.config
```
Verify the env is correct:
```bash
fw_printenv bootargs osmem sensor
```
Should show `mem=39M ... mmz_allocator=gk`, `osmem=39M`, `sensor=imx307`.

### Step 6 — Configure majestic (IRcut / night mode)
Edit `/etc/majestic.yaml`. Find the `nightMode:` section and set:
```yaml
nightMode:
  colorToGray: true
  irCutPin1: 9
  irCutPin2: 8
  irCutSingleInvert: false
  lightMonitor: true
  lightSensorInvert: false
  minThreshold: 1150
  maxThreshold: 20000
  monitorDelay: 5
```

These threshold values work for this camera/room setup but may need tuning depending on IR LED strength and placement. See CLAUDE.md for ISP metric reference values.

Restart majestic:
```bash
/etc/init.d/S95majestic restart
```

Test IRcut switching:
```bash
curl http://<cam-ip>/night/on    # night mode: grayscale, IR pass-through
curl http://<cam-ip>/night/off   # day mode: color, IR blocked
```

**IRcut GPIO map:** GPIO 9 = night (filter out), GPIO 8 = day (filter in). The `irCutPin1/2` in majestic are reversed from GPIO number order.

**White LED:** GPIO 4 is available if you want to wire it up. The preference here is to leave it under manual control only — do not add it to auto-switching logic. Manual control:
```bash
echo "4" > /sys/class/gpio/export
echo "out" > /sys/class/gpio/gpio4/direction
echo "1" > /sys/class/gpio/gpio4/value   # on
echo "0" > /sys/class/gpio/gpio4/value   # off
```

### Step 7 — Set root password
```bash
passwd root
```

### Step 8 — Cold boot verification
This is the only real test. Power cycle via the smart switch (not `reboot`):
```bash
HA_TOKEN=$(cat HA_API_TOKEN | tr -d '\n')
curl -s -X POST "http://garzas.lan:8123/api/services/switch/turn_off" \
  -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "switch.misc_plug_2"}'
sleep 5
curl -s -X POST "http://garzas.lan:8123/api/services/switch/turn_on" \
  -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "switch.misc_plug_2"}'
```

Watch UART. You must see all of these before declaring success:
- `U-Boot 2016.11-gcf29676-dirty` — correct U-Boot booted
- `Kernel command line: mem=39M ... mmz_allocator=gk` — correct bootargs
- `mmz_start: 0x42700000, mmz_size: 25M` — MMZ correct
- `Starting majestic: OK` — majestic auto-started
- Camera reachable via SSH and `http://<ip>/image.jpg` returns 200

---

## Recovery

If the camera becomes unreachable after a bad configuration or botched reboot:
```bash
source venv/bin/activate
python3 ram_boot.py
```

This injects the RAM U-Boot via bootROM (bypassing whatever is on NOR), boots OpenIPC with explicit correct bootargs, and runs diagnostics over SSH. From there you can fix the NOR env or reflash entirely.

---

## RTSP / Streams
Once running:
```
RTSP:     rtsp://<cam-ip>:554/stream=0
MJPEG:    http://<cam-ip>/mjpeg
Snapshot: http://<cam-ip>/image.jpg
```

---

## Flash Layout Reference
```
0x000000–0x03FFFF  mtd0  boot       256KB   U-Boot binary
0x030000                            (inside mtd0) U-Boot env location
0x040000–0x04FFFF  mtd1  env        64KB    (unused — env is at mtd0@0x30000)
0x050000–0x24FFFF  mtd2  kernel     2MB     Linux kernel uImage
0x250000–0x89FFFF  mtd3  rootfs     ~6.5MB  SquashFS root (read-only)
0x8A0000–0xFFFFFF  mtd4  rootfs_data ~7.5MB JFFS2 overlay (read-write, persists reboots)
```
