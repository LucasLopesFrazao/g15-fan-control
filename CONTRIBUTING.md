# Contributing

Thanks for helping! Bug reports, model compatibility reports, translations
and code are all welcome.

## Reporting a model

The most useful contribution is telling us whether your laptop works. Use the
["Report a model"](https://github.com/LucasLopesFrazao/g15-fan-control/issues/new?template=new_model.yml)
issue form and paste the commands it asks for.

## Project layout

```
g15fan/common.py   sysfs discovery, config validation, curve math (shared)
g15fan/daemon.py   root service: reads temps, applies the curve via fanN_boost
g15fan/gui.py      GTK 4 / libadwaita editor (runs as the user)
g15fan/i18n.py     translations
data/              systemd unit and .desktop entry
tests/             unit tests against a fake sysfs tree
install.sh         installer (/opt/g15-fan, /etc/g15-fan, systemd)
```

## Development

```sh
python3 -m unittest discover -s tests -v
PYTHONPATH=. python3 -m g15fan.gui
```

The tests don't need the hardware or root. They build a fake `/sys` tree and
point the code at it with `G15FAN_SYSFS`. Please add a test for any daemon
behaviour you change.

Things the daemon must keep guaranteeing (there are tests for each):

- It never writes anything outside `fanN_boost` and the platform profile.
- With no readable temperature, it goes to 100%.
- Stopping, disabling or crashing out of the loop always calls `release()`,
  which sets boost 0 and restores the profile.
- A bad config file (invalid JSON, a symlink, a FIFO, a huge file, absurd
  numbers) never crashes it or makes it block.

## Translations

Add a dictionary to [`g15fan/i18n.py`](g15fan/i18n.py) keyed by the English
string, and register it in `TRANSLATIONS` under its language code (for
example `"es"`). Also add `Name[xx]` / `Comment[xx]` to
`data/g15-fan.desktop`.

## Pull requests

- Keep them focused, one change per PR.
- Run the tests before pushing. CI runs them on Python 3.10, 3.12 and 3.13,
  plus shellcheck and validation of the desktop entry and the systemd unit.
