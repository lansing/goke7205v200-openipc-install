#!/bin/bash
# Run once with sudo to enable macOS built-in tftpd
# Usage: sudo bash setup_tftp.sh

set -e
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
TFTP_ROOT="/private/tftpboot"

mkdir -p "$TFTP_ROOT"

for f in uImage.gk7205v200 rootfs.squashfs.gk7205v200; do
    echo "Copying $f -> $TFTP_ROOT/"
    cp "$SCRIPT_DIR/$f" "$TFTP_ROOT/$f"
    chmod 644 "$TFTP_ROOT/$f"
done

echo "Copying u-boot/gk7205v200.bin -> $TFTP_ROOT/u-boot/"
mkdir -p "$TFTP_ROOT/u-boot"
cp "$SCRIPT_DIR/u-boot/gk7205v200.bin" "$TFTP_ROOT/u-boot/gk7205v200.bin"
chmod 644 "$TFTP_ROOT/u-boot/gk7205v200.bin"

# Load (or reload) the built-in tftpd
launchctl unload /System/Library/LaunchDaemons/tftp.plist 2>/dev/null || true
launchctl load -F /System/Library/LaunchDaemons/tftp.plist

echo ""
echo "TFTP server running on port 69, root: $TFTP_ROOT"
echo "Test: tftp 127.0.0.1 <<< 'get uImage.gk7205v200 /tmp/test && echo OK'"
