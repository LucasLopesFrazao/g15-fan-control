#!/usr/bin/env bash
# Installs the fan curve daemon (systemd) and the GTK app.
# Usage: sudo ./install.sh
set -euo pipefail

if [[ $EUID -ne 0 ]]; then
    echo "Run with sudo: sudo ./install.sh" >&2
    exit 1
fi

SRC="$(cd "$(dirname "$0")" && pwd)"
OWNER="${SUDO_USER:-root}"
CONF_DIR=/etc/g15-fan
CONF="$CONF_DIR/config.json"

if ! grep -qsx 'alienware_wmi' /sys/class/hwmon/hwmon*/name; then
    echo "Warning: no 'alienware_wmi' hwmon found right now." >&2
    echo "         The service will keep retrying until the driver is loaded (Linux >= 6.15)." >&2
fi

echo "==> Dependencies (GTK 4, libadwaita, PyGObject + cairo)"
if command -v apt-get >/dev/null && command -v dpkg-query >/dev/null; then
    PKGS=(python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1)
    MISSING=()
    for p in "${PKGS[@]}"; do
        # ${Status} is a dpkg-query format string, not a shell variable.
        # shellcheck disable=SC2016
        dpkg-query -W -f='${Status}' "$p" 2>/dev/null | grep -q 'install ok installed' || MISSING+=("$p")
    done
    if ((${#MISSING[@]})); then
        apt-get update
        apt-get install -y --no-install-recommends "${MISSING[@]}"
    fi
fi
if ! (cd / && /usr/bin/python3 -I -c 'import gi; gi.require_version("Gtk", "4.0"); gi.require_version("Adw", "1"); gi.require_foreign("cairo"); from gi.repository import Gtk, Adw') 2>/dev/null; then
    echo "Warning: PyGObject with GTK 4, libadwaita and cairo support was not found." >&2
    echo "         The service will work, but install them for the app (see README)." >&2
fi

echo "==> Copying files to /opt/g15-fan"
rm -rf /opt/g15-fan
install -d /opt/g15-fan/g15fan
install -m 0644 "$SRC"/g15fan/*.py /opt/g15-fan/g15fan/

echo "==> Launcher and menu entry"
cat > /usr/local/bin/g15-fan-gui <<'SH'
#!/bin/sh
cd /opt/g15-fan && exec /usr/bin/python3 -s -m g15fan.gui "$@"
SH
chmod 0755 /usr/local/bin/g15-fan-gui
install -m 0644 "$SRC/data/g15-fan.desktop" /usr/share/applications/g15-fan.desktop

echo "==> Config in $CONF (editable by $OWNER)"
# The directory stays root-owned; only the file itself belongs to the user,
# so the app can save without a password but nobody can plant symlinks here.
install -d -o root -g root -m 0755 "$CONF_DIR"
if [[ -L "$CONF" || ( -e "$CONF" && ! -f "$CONF" ) ]]; then
    echo "    $CONF is not a regular file; replacing it with the default config"
    rm -f "$CONF"
fi
if [[ ! -f "$CONF" ]]; then
    # Run from a root-owned directory so nothing in the caller's cwd gets imported.
    (cd /opt/g15-fan && G15FAN_CONFIG="$CONF" /usr/bin/python3 -s -c \
        'from g15fan import common as c; c.save_config(c.DEFAULT_CONFIG)')
fi
chown -h "$OWNER": "$CONF"
chmod 0644 "$CONF"

echo "==> systemd service"
install -m 0644 "$SRC/data/g15-fan.service" /etc/systemd/system/g15-fan.service
systemctl daemon-reload
systemctl enable g15-fan.service
systemctl restart g15-fan.service
sleep 2
systemctl --no-pager --lines=8 status g15-fan.service || true

echo
echo "Done. Open \"G15 Fan Control\" from the app menu, or run: g15-fan-gui"
