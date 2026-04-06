# GK7205V200 OpenIPC Install — Claude Guidelines

## Golden Rule
**Do not declare victory until you have witnessed a full cold power cycle with the camera on the network and majestic streaming.** SSH working alone is not enough.

## Hardware Context
- SoC: GK7205V200 (64MB RAM: 0x40000000–0x43FFFFFF)
- Sensor: Sony imx307
- NOR flash: 16MB (mtd0=boot 256k, mtd1=env 64k, mtd2=kernel 2MB, mtd3=rootfs ~6.5MB, mtd4=rootfs_data JFFS2)
- UART: `/dev/tty.usbserial-BG01OQ8C` @ 115200
- Camera IP: assigned by DHCP via Mac Internet Sharing (bridge100, gateway 192.168.2.1)
- U-Boot has fixed MAC `00:00:23:34:45:66` → typically gets 192.168.2.15
- SSH: `root@<camera-ip>`, password `12345` (factory) or `max` (configured)

**⚠️ UART TX must be connected.** If the host's TX wire is disconnected, the port opens but you see zero bytes — boot output is silent, bootROM handshakes never register, and both scripts hang at `Waiting for bootROM handshake` with no visible error. Always verify bidirectional communication before attempting flash.

## Power Cycling
Use the Home Assistant API. Token in `HA_API_TOKEN`, entity `switch.misc_plug_2`.

```bash
HA_TOKEN=$(cat HA_API_TOKEN | tr -d '\n')
curl -s -X POST "http://garzas.lan:8123/api/services/switch/turn_off" \
  -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "switch.misc_plug_2"}'
sleep 4
curl -s -X POST "http://garzas.lan:8123/api/services/switch/turn_on" \
  -H "Authorization: Bearer $HA_TOKEN" -H "Content-Type: application/json" \
  -d '{"entity_id": "switch.misc_plug_2"}'
```

## Initial Flash
```bash
source venv/bin/activate
sudo bash setup_tftp.sh       # once, sets up macOS tftpd
python3 flash_openipc.py      # flashes u-boot, kernel, rootfs via TFTP
```

`flash_openipc.py` flashes `u-boot/gk7205v200.bin` (the RAM U-Boot) directly to NOR. Do NOT use `u-boot-gk7205v200-universal.bin` — it has no UART console output and silently hangs on cold boot.

**⚠️ macOS tftpd + large rootfs:** The ~6.5MB rootfs transfer over the macOS built-in tftpd is unreliable. If you see `T T T T` in the TFTP loading progress bar, the transfer is timing out. Fix: set `setenv netretry yes` in U-Boot before transferring, or switch to `tftp-hpa` with 1428-byte blocks. The `flash_openipc.py` script now sets `netretry yes` automatically.

## Recovery (camera unreachable)
```bash
source venv/bin/activate
python3 ram_boot.py
```
Injects RAM U-Boot via bootROM UART protocol, boots OpenIPC with correct bootargs, runs diagnostics over SSH.

## Critical Boot 
Parameters
`mem=39M` is non-negotiable:
```
Physical RAM:    0x40000000–0x43FFFFFF  (64MB)
Linux (mem=39M): 0x40000000–0x426FFFFF (39MB)
MMZ:             0x42700000–0x43FFFFFF (25MB)
```
`mmz_allocator=gk` must also be in bootargs. Without both, Goke MPP modules fail → `/dev/sys` never created → majestic cannot start.

## U-Boot Env Location
The flashed U-Boot (`u-boot/gk7205v200.bin`) reads env from **mtd0 at offset 0x030000**.

`/etc/fw_env.config` in the JFFS2 overlay must contain:
```
/dev/mtd0	0x30000	0x10000	0x10000
```

## Post-Flash SSH Steps (do these after first boot)

### 1. Fix load_goke
`os_mem_size` must be hardcoded to 39. Check/fix:
```bash
sed -n '18p' /usr/bin/load_goke   # should say: os_mem_size=39
# If not:
sed -i 's/^os_mem_size=.*/os_mem_size=39/' /usr/bin/load_goke
chmod 755 /usr/bin/load_goke
```

### 2. Fix fw_env.config
```bash
echo -e "/dev/mtd0\t0x30000\t0x10000\t0x10000" > /etc/fw_env.config
```

### 3. Configure majestic for IRCut / night mode
Edit `/etc/majestic.yaml`, set the `nightMode` section:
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
Restart: `/etc/init.d/S95majestic restart`

Manual day/night control:
```bash
curl http://<cam-ip>/night/on    # night mode (IR, grayscale)
curl http://<cam-ip>/night/off   # day mode (color)
```

## Known GPIO Map (imx307 camera)
| GPIO | Function | Notes |
|------|----------|-------|
| 4 | White LED | Manual only — never add to auto-switching |
| 8 | IRcut motor pin2 | Day pulse: HIGH→LOW |
| 9 | IRcut motor pin1 | Night pulse: HIGH→LOW |

Note: `irCutPin1=9, irCutPin2=8` in majestic (reversed from GPIO number order — majestic drives pin1 HIGH for night).

IR LEDs are controlled by an optical sensor automatically — no GPIO needed.

## Known Gotcha: overlayfs strips execute bits
`sed -i` on overlayfs creates a new inode that loses execute permission. After any `sed -i` on scripts:
```bash
chmod 755 /usr/bin/load_goke /etc/init.d/S70vendor
```
Symptom: `load_goke: Permission denied`, no modules loaded, `/dev/sys` missing.

## Diagnosing Boot Issues
```bash
dmesg | grep -E "MMZ|mmz_start|Add MMZ|osal"  # must show NO errors
ls /dev/sys                                     # must exist
lsmod | grep gk7205                             # all modules loaded
curl -s http://localhost/metrics | grep -E "isp_avelum|night_enabled"
```
If `Add MMZ failed: PHYS(0x42000000...)` → `os_mem_size` is 32, not 39. Re-apply the fix above.

## Light Monitor Thresholds (ISP gain-based, no hardware sensor)
| State | isp_exptime | isp_again | isp_avelum |
|-------|-------------|-----------|------------|
| Night mode, lights on  | ~13000 | 1024  | ~48 |
| Night mode, lights off | ~40000 | 1175  | ~60 |
| Day mode, lights off   | ~93000 | 22924 | 140 (exposureismax=1) |

`maxThreshold: 20000` reliably triggers day→night (again spikes to ~23000 in dark day mode).
`minThreshold: 1150` triggers night→day when sufficient visible light is present (night mode gain ~1300 with IR only, drops below 1150 when room lights on).
These values may require tuning depending on camera placement and IR LED strength.
