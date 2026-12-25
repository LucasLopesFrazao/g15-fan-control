# G15 Fan Control

[![tests](https://github.com/LucasLopesFrazao/g15-fan-control/actions/workflows/tests.yml/badge.svg)](https://github.com/LucasLopesFrazao/g15-fan-control/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**[Leia em português](README.pt-BR.md)**

Custom fan curves on Linux for the **Dell G15** and other **Dell G / Alienware**
laptops that use the AWCC firmware interface. It is the Linux equivalent of
the "Fan Boost" sliders in Alienware Command Center.

![screenshot](docs/screenshot.png)

On many of these laptops, Linux leaves the fans on the firmware's quiet curve
unless you switch to *Performance* mode. This project adds a small root
service that drives the fans from a temperature curve, and a GTK 4 app to
edit that curve.

## Features

- Separate curve for the CPU fan and the GPU fan. Each fan can follow the CPU
  temperature, the GPU temperature, or whichever is hotter.
- A drag-and-drop curve editor with live temperatures, RPM and the boost
  currently applied.
- Presets: Quiet, Balanced, Aggressive, and BIOS only.
- Hysteresis and a smooth ramp-down, so the fans don't pulse.
- Safe by design:
  - The fans never spin slower than the firmware curve of the active thermal
    profile.
  - If no temperature sensor responds, it goes to full speed.
  - It hands control back to the BIOS when stopped or uninstalled.
- Reads the GPU temperature from the NVIDIA driver when the firmware sensor
  is wrong. It only asks while the GPU is already awake, so an idle dGPU is
  never woken up.
- A watchdog for a firmware quirk: if the fans freeze at one speed while
  the curve asks for more, it resets the firmware fan control by itself.
  There is also a **Reset** button for doing it by hand.
- English and Brazilian Portuguese, picked from your system language.

## How it works

The firmware doesn't expose raw PWM control. Since Linux 6.15, the
`alienware_wmi` driver exposes a **fan boost** value per fan, from 0 to 255,
at `/sys/class/hwmon/hwmonN/fanM_boost`. The kernel documents it as:

```
pwm = pwm_bios + (boost / 255) * (pwm_max - pwm_bios)
```

So on the curve, **0% means "exactly what the BIOS would do"** and **100%
means full speed**. The curve sets a *minimum* speed on top of the firmware's
own behaviour.

On some models the boost only takes effect in the `custom` thermal profile.
By default the service switches to `custom` and keeps it there. It restores
your previous profile when it stops, even after a crash: the profile it
replaced is saved in `/var/lib/g15-fan`. Keep in mind that `custom` has its
own firmware fan curve and power limits, which can differ from
`balanced` / `performance`. "0%" then means "the `custom` firmware curve".

| Component | What it does |
|---|---|
| `g15-fan.service` (root) | Every 2 s it reads the temperatures, interpolates the curve and writes `fanN_boost`. It re-applies the boost if the firmware resets it (for example after suspend). |
| **G15 Fan Control** (app) | Edits `/etc/g15-fan/config.json`. The service picks up changes within 2 s, with no restart needed. |

## Compatibility

| Model | Distro / kernel | Status |
|---|---|---|
| Dell G15 5515 (Ryzen) | Ubuntu 24.04, Linux 7.0 | ✅ works |

Other Dell G-series and Alienware laptops whose `alienware_wmi` driver exposes
`fan*_boost` should work too. Please
[report your model](https://github.com/LucasLopesFrazao/g15-fan-control/issues/new?template=new_model.yml),
whether it works or not.

**Check whether your laptop is supported:**

```sh
grep -l alienware_wmi /sys/class/hwmon/hwmon*/name   # must print a path
ls /sys/class/hwmon/hwmon*/fan*_boost                # must list fan1_boost, fan2_boost…
uname -r                                             # 6.15 or newer
```

If those files are missing, your kernel is too old or your model doesn't
support the AWCC fan interface. On Ubuntu 24.04 LTS, the HWE kernel
(`linux-generic-hwe-24.04`) is recent enough.

## Install

Requirements: a systemd-based distro, Python 3.10 or newer, GTK 4, and
libadwaita 1.4 or newer (Ubuntu 24.04 or newer, Fedora 39 or newer, and
similar). The installer pulls in the packages it needs with `apt`. On other
distros, install the equivalents of `python3-gi`, `python3-gi-cairo`,
`gir1.2-gtk-4.0` and `gir1.2-adw-1` first.

```sh
git clone https://github.com/LucasLopesFrazao/g15-fan-control.git
cd g15-fan-control
sudo ./install.sh
```

Then open **G15 Fan Control** from your app menu, or run `g15-fan-gui`.

The installer:

- copies the program to `/opt/g15-fan`
- creates `/etc/g15-fan/config.json`, owned by your user so the app can save
  without a password
- installs a menu entry and the `g15-fan-gui` launcher
- enables and starts `g15-fan.service`

To update, run `git pull && sudo ./install.sh` again. Your config is kept.

## Usage

- **Drag** points to change the curve. **Double-click** adds a point and
  **right-click** removes one.
- Click **Apply** to save. The service uses the new curve within 2 seconds.
- **Control the fans** off: the BIOS is fully in charge again, exactly as
  before.
- **Use the "custom" thermal profile**: needed on some models. While it is on,
  GNOME's power mode selector is overridden. Turn it off if you'd rather use
  GNOME's power modes; the boost may then have less or no effect.

## Configuration file

`/etc/g15-fan/config.json`. The app writes it, but you can also edit it by
hand:

```json
{
  "enabled": true,
  "set_custom_profile": true,
  "interval": 2.0,
  "hysteresis": 3,
  "gpu_temp_source": "auto",
  "reset_request": 0,
  "fans": {
    "1": { "sensor": "cpu", "curve": [[35, 0], [50, 15], [65, 35], [75, 60], [85, 100]] },
    "2": { "sensor": "gpu", "curve": [[35, 0], [50, 15], [65, 35], [75, 60], [85, 100]] }
  }
}
```

| Key | Meaning |
|---|---|
| `enabled` | `false` hands the fans back to the BIOS. |
| `set_custom_profile` | Switch to the `custom` thermal profile and keep it while running. |
| `interval` | Seconds between updates (0.5 to 10). |
| `hysteresis` | °C the temperature must fall before the fans slow down (0 to 15). |
| `reset_request` | Changing this number resets the firmware fan control once. It is what the app's **Reset** button does. |
| `gpu_temp_source` | `auto`: read the GPU temperature from the NVIDIA driver while the GPU is awake, and use the firmware sensor otherwise. `firmware`: always use the firmware sensor. |
| `fans.N.sensor` | `cpu`, `gpu` or `max` (the hotter of the two). |
| `fans.N.curve` | Up to 10 `[temperature °C, boost %]` points, 20 to 100 °C. |

Invalid values are clamped or replaced by defaults. A broken file is ignored,
and the last good config stays active.

## Troubleshooting

```sh
systemctl status g15-fan           # is it running?
journalctl -u g15-fan -b -f        # live log
sudo systemctl restart g15-fan     # restart
sudo systemctl stop g15-fan        # give control back to the BIOS (until next boot)
```

- **"Missing package python3-gi-cairo"**: run `sudo apt install python3-gi-cairo`.
- **The service log says the hwmon was not found**: see
  [Compatibility](#compatibility). The service keeps retrying every 5 s, in
  case the driver loads late.
- **Fans don't react to the curve**: make sure "Use the custom thermal
  profile" is on and the *Thermal profile* row in the app says `custom`.
- **The fans get stuck at one speed**: on the G15 5515 the firmware can
  stop obeying the boost, with the RPM frozen (seen at 3600/800 RPM with the
  CPU at 82 °C). Cycling the thermal profile fixes it. The service does this
  automatically when the RPM stays frozen for 20 s, well below what the
  boost implies. After 3 failed resets in a row it leaves the fans to the
  BIOS for 10 minutes, and the app shows a banner. You can also press
  **Reset** in the app. The log shows `watchdog:` lines when this happens.
- **The GPU shows 3 °C (also in `sensors`)**: the firmware's GPU sensor is
  stuck on some models, including the G15 5515. The app ignores readings
  under 15 °C and reads the real value from the NVIDIA driver (`nvidia-smi`),
  shown as "(NVIDIA)". If the GPU is asleep or `nvidia-smi` is missing, the
  GPU fan follows the CPU temperature, shown as "(CPU)". `sensors` keeps
  showing 3 °C because it reads the firmware directly.
- **My GNOME power mode keeps changing back**: this is expected while the
  custom profile option is on. Turn it off to use GNOME's modes.

## Uninstall

```sh
sudo ./uninstall.sh          # keeps /etc/g15-fan/config.json
sudo ./uninstall.sh --purge  # also removes the config
```

Stopping the service sets every fan boost back to 0 and restores the thermal
profile you had before.

## Development

```sh
python3 -m unittest discover -s tests -v                        # uses a fake sysfs, no hardware needed
PYTHONPATH=. python3 -m g15fan.gui                              # run the app from the checkout
G15FAN_LANG=pt PYTHONPATH=. python3 -m g15fan.gui               # force a language
```

To run the daemon from the checkout against the real hardware, stop the
installed service first (`sudo systemctl stop g15-fan`), or the two will
fight:

```sh
sudo G15FAN_CONFIG=/tmp/test.json PYTHONPATH=. python3 -m g15fan.daemon
```

- `G15FAN_SYSFS` points everything at a fake `/sys` tree. The tests use it.
- `G15FAN_CONFIG` overrides the config path.
- `G15FAN_LANG` forces the UI language (`en`, `pt`).

To add a translation, add a table to
[`g15fan/i18n.py`](g15fan/i18n.py). See [CONTRIBUTING.md](CONTRIBUTING.md).

## Security notes

- Only the daemon runs as root. Besides sysfs, the only program it runs is
  `nvidia-smi`, at most every 10 s and only while the GPU is awake.
- The daemon reads a single config file, owned by your user, in a
  root-owned directory. It refuses symlinks, FIFOs, devices and
  files over 64 KiB, and validates and clamps every value.
- The app runs as your user. It reads the world-readable sensors from sysfs
  and the daemon's status file in `/run/g15-fan`, and writes the config
  file. It only asks for your password through
  `pkexec` in two cases: to create the config file when it's missing, and to
  start the service from the banner.
- The systemd unit uses `ProtectSystem=strict`, `ProtectHome`, `PrivateTmp`
  and `NoNewPrivileges`.

## Disclaimer

This is an unofficial project, not affiliated with or endorsed by Dell or
Alienware. It only uses the interface the upstream Linux kernel driver
already exposes. You use it at your own risk; see the [license](LICENSE).

## License

[MIT](LICENSE)
