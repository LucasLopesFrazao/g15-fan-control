"""Shared helpers: sysfs discovery, config handling and curve math.

The Alienware/Dell G-series AWCC interface (kernel driver ``alienware_wmi``)
does not allow direct PWM control. Instead it exposes ``fanN_boost``
(0-255) which lifts the firmware curve towards the maximum speed:

    pwm = pwm_base + (boost / 255) * (pwm_max - pwm_base)

So a boost of 0 means "exactly what the BIOS would do" and the curve we
manage here is a *minimum* fan speed on top of the firmware behaviour.
"""

import json
import os
import stat

# Allows tests to point everything at a fake sysfs tree.
SYSFS = os.environ.get("G15FAN_SYSFS", "/sys")
CONFIG_PATH = os.environ.get("G15FAN_CONFIG", "/etc/g15-fan/config.json")

HWMON_NAME = "alienware_wmi"
PROFILE_NAME = "alienware-wmi"

SENSORS = ("cpu", "gpu", "max")
FANS = ("1", "2")  # fan1 = CPU fan, fan2 = GPU fan on the G15

MIN_TEMP, MAX_TEMP = 20, 100
MAX_POINTS = 10

PRESETS = {
    "quiet": [[40, 0], [60, 0], [70, 20], [80, 50], [90, 100]],
    "balanced": [[35, 0], [50, 15], [65, 35], [75, 60], [85, 100]],
    "aggressive": [[30, 15], [45, 30], [60, 55], [70, 80], [80, 100]],
}

DEFAULT_CONFIG = {
    "enabled": True,
    "set_custom_profile": True,
    "interval": 2.0,
    "hysteresis": 3,
    "fans": {
        "1": {"sensor": "cpu", "curve": PRESETS["balanced"]},
        "2": {"sensor": "gpu", "curve": PRESETS["balanced"]},
    },
}


# --------------------------------------------------------------------------
# sysfs
# --------------------------------------------------------------------------

def read_str(path):
    with open(path) as f:
        return f.read().strip()


def read_int(path):
    return int(read_str(path))


def find_hwmon():
    base = os.path.join(SYSFS, "class", "hwmon")
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return None
    for entry in entries:
        path = os.path.join(base, entry)
        try:
            if read_str(os.path.join(path, "name")) == HWMON_NAME:
                return path
        except OSError:
            continue
    return None


def find_profile_dir():
    base = os.path.join(SYSFS, "class", "platform-profile")
    try:
        entries = sorted(os.listdir(base))
    except OSError:
        return None
    for entry in entries:
        path = os.path.join(base, entry)
        try:
            if read_str(os.path.join(path, "name")) == PROFILE_NAME:
                return path
        except OSError:
            continue
    return None


def temp_index(hwmon, label):
    """Return the hwmon temp index whose label matches ('CPU' / 'GPU')."""
    for i in range(1, 10):
        try:
            if read_str(os.path.join(hwmon, f"temp{i}_label")).upper() == label:
                return i
        except OSError:
            continue
    return None


def read_temps(hwmon):
    """Return {'cpu': float|None, 'gpu': float|None} in degrees Celsius."""
    temps = {}
    for key, label in (("cpu", "CPU"), ("gpu", "GPU")):
        idx = temp_index(hwmon, label)
        value = None
        if idx is not None:
            try:
                raw = read_int(os.path.join(hwmon, f"temp{idx}_input"))
                # 0 or absurd values mean the sensor is asleep/broken.
                if 1000 <= raw <= 125000:
                    value = raw / 1000.0
            except (OSError, ValueError):
                pass
        temps[key] = value
    return temps


def sensor_temp(temps, sensor):
    """Pick the temperature for a fan, falling back to whatever is available."""
    valid = [t for t in temps.values() if t is not None]
    if not valid:
        return None
    if sensor == "max":
        return max(valid)
    t = temps.get(sensor)
    return t if t is not None else max(valid)


def read_fan(hwmon, fan):
    info = {"label": f"Fan {fan}", "rpm": None, "max": None, "boost": None}
    for key, attr in (("label", "label"), ("rpm", "input"), ("max", "max"), ("boost", "boost")):
        try:
            raw = read_str(os.path.join(hwmon, f"fan{fan}_{attr}"))
            info[key] = raw if key == "label" else int(raw)
        except (OSError, ValueError):
            pass
    return info


# --------------------------------------------------------------------------
# config
# --------------------------------------------------------------------------

def _clamp(v, lo, hi):
    return max(lo, min(hi, v))


def _number(v, lo, hi):
    """Clamp a JSON number into [lo, hi]; None if it is not a sane number."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        v = float(v)
    except OverflowError:
        return float(hi) if v > 0 else float(lo)
    if v != v:  # NaN
        return None
    return float(_clamp(v, lo, hi))


def sanitize_curve(curve):
    """Return a valid, sorted curve or raise ValueError."""
    if not isinstance(curve, list) or not curve:
        raise ValueError("curve must be a non-empty list")
    points = []
    for p in curve[:MAX_POINTS]:
        if not (isinstance(p, (list, tuple)) and len(p) == 2):
            raise ValueError(f"bad point {p!r}")
        t, pct = _number(p[0], MIN_TEMP, MAX_TEMP), _number(p[1], 0, 100)
        if t is None or pct is None:
            raise ValueError(f"bad point {p!r}")
        points.append([round(_clamp(t, MIN_TEMP, MAX_TEMP)), round(_clamp(pct, 0, 100))])
    points.sort(key=lambda p: p[0])
    # Drop duplicate temperatures (keep the highest speed for safety).
    dedup = []
    for t, pct in points:
        if dedup and dedup[-1][0] == t:
            dedup[-1][1] = max(dedup[-1][1], pct)
        else:
            dedup.append([t, pct])
    return dedup


def sanitize_config(raw):
    """Merge a user config over the defaults, validating every field."""
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))  # deep copy
    if not isinstance(raw, dict):
        return cfg
    if isinstance(raw.get("enabled"), bool):
        cfg["enabled"] = raw["enabled"]
    if isinstance(raw.get("set_custom_profile"), bool):
        cfg["set_custom_profile"] = raw["set_custom_profile"]
    interval = _number(raw.get("interval"), 0.5, 10.0)
    if interval is not None:
        cfg["interval"] = interval
    hysteresis = _number(raw.get("hysteresis"), 0, 15)
    if hysteresis is not None:
        cfg["hysteresis"] = hysteresis
    fans = raw.get("fans")
    if isinstance(fans, dict):
        for fan in FANS:
            f = fans.get(fan)
            if not isinstance(f, dict):
                continue
            if f.get("sensor") in SENSORS:
                cfg["fans"][fan]["sensor"] = f["sensor"]
            try:
                cfg["fans"][fan]["curve"] = sanitize_curve(f.get("curve"))
            except (ValueError, TypeError, OverflowError):
                pass
    return cfg


MAX_CONFIG_BYTES = 64 * 1024


def load_config(path=None):
    """Load and sanitize the config.

    The daemon runs as root and the file is owned by the user, so this
    refuses symlinks, FIFOs and devices (which could block or exhaust
    memory) and caps the size. Raises OSError/ValueError on any problem.
    """
    fd = os.open(path or CONFIG_PATH, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError("config is not a regular file")
        data = os.read(fd, MAX_CONFIG_BYTES + 1)
    finally:
        os.close(fd)
    if len(data) > MAX_CONFIG_BYTES:
        raise ValueError("config too large")
    try:
        raw = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, RecursionError) as e:
        raise ValueError(f"invalid config: {e.__class__.__name__}") from None
    return sanitize_config(raw)


def save_config(cfg, path=None):
    """Write the config in place (no temp files, never follows symlinks).

    /etc/g15-fan is root-owned; only config.json itself belongs to the
    user, so we cannot (and should not) create temp files next to it. The
    daemon tolerates a half-written file: it keeps the previous config and
    retries on the next tick.
    """
    path = path or CONFIG_PATH
    cfg = sanitize_config(cfg)
    data = (json.dumps(cfg, indent=2) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o644)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError(f"{path} is not a regular file")
        os.ftruncate(fd, 0)
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)
    return cfg


# --------------------------------------------------------------------------
# curve math
# --------------------------------------------------------------------------

def interpolate(curve, temp):
    """Linear interpolation of a sorted [[temp, pct], ...] curve."""
    if temp <= curve[0][0]:
        return float(curve[0][1])
    if temp >= curve[-1][0]:
        return float(curve[-1][1])
    for (t0, p0), (t1, p1) in zip(curve, curve[1:]):
        if t0 <= temp <= t1:
            if t1 == t0:
                return float(max(p0, p1))
            return p0 + (p1 - p0) * (temp - t0) / (t1 - t0)
    return float(curve[-1][1])


def pct_to_boost(pct):
    return int(round(_clamp(pct, 0, 100) * 255 / 100))


def boost_to_pct(boost):
    return boost * 100.0 / 255
