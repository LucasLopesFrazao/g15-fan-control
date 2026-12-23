#!/usr/bin/env bash
# Removes everything and hands the fans back to the BIOS.
# Usage: sudo ./uninstall.sh [--purge]   (--purge also deletes /etc/g15-fan)
set -euo pipefail
[[ $EUID -eq 0 ]] || { echo "Run with sudo" >&2; exit 1; }

# Stopping the service resets the boost to 0 and restores the thermal profile.
systemctl disable --now g15-fan.service 2>/dev/null || true
rm -f /etc/systemd/system/g15-fan.service
systemctl daemon-reload
rm -rf /opt/g15-fan
rm -f /usr/local/bin/g15-fan-gui /usr/share/applications/g15-fan.desktop
if [[ "${1:-}" == "--purge" ]]; then
    rm -rf /etc/g15-fan
fi
echo "Removed."
