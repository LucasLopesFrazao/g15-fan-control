"""Root daemon: applies the configured fan curves through fanN_boost."""

import json
import os
import signal
import sys
import time

from . import common as c

DOWN_STEP_PCT = 5.0       # max decrease per tick, so fans spin down smoothly
REWRITE_EVERY_S = 30.0    # rewrite boost periodically even if unchanged
_UNSET = object()         # "config never loaded" marker
# systemd sets STATE_DIRECTORY from StateDirectory= in the unit.
STATE_DIR = os.environ.get("G15FAN_STATE") or os.environ.get("STATE_DIRECTORY") or ""


class HwmonGone(Exception):
    """The alienware_wmi hwmon disappeared (driver unloaded/reloaded)."""


def log(msg):
    print(msg, flush=True)


def write_str(path, value):
    with open(path, "w") as f:
        f.write(str(value))


NVIDIA_INTERVAL_S = 10.0  # min seconds between nvidia-smi calls
NVIDIA_FIND_EVERY_S = 60.0

# Watchdog: the G15 5515 firmware can stop obeying fan boost (RPM frozen while
# we ask for full speed). Cycling the thermal profile un-sticks it.
STUCK_MIN_BOOST = 128     # only judge the fans while asking for >= 50%
STUCK_WINDOW_S = 20.0     # RPM identical for this long = frozen
KICK_COOLDOWN_S = 60.0    # min time between two resets
KICK_SETTLE_S = 3.0       # time on the other profile during a reset
KICK_FORGET_S = 300.0     # a reset that held this long counts as a success
MAX_KICKS = 3             # consecutive resets before giving up
KICK_GRACE_S = 30.0       # after a reset the firmware reads 0 RPM for ~12 s
PAUSE_S = 600.0           # after giving up: BIOS control, retry after this


class StuckDetector:
    """Flags a fan whose RPM reading hasn't changed for STUCK_WINDOW_S while
    we ask for a high boost and it spins well below what that boost implies
    (pwm >= boost/255 * max). A healthy fan sitting on a plateau at high
    speed is never flagged."""

    def __init__(self):
        self.last = {}    # fan -> rpm
        self.since = {}   # fan -> time the rpm last changed (or tracking began)

    def reset(self):
        self.last.clear()
        self.since.clear()

    def observe(self, now, fan, boost, rpm, fan_max=None):
        slow = not fan_max or rpm is None or rpm < 0.8 * boost / 255 * fan_max
        if boost < STUCK_MIN_BOOST or rpm is None or not slow:
            self.since.pop(fan, None)
            self.last.pop(fan, None)
            return False
        if fan not in self.since or self.last.get(fan) != rpm:
            self.last[fan] = rpm
            self.since[fan] = now
            return False
        return now - self.since[fan] >= STUCK_WINDOW_S


class NvidiaTemp:
    """GPU temperature from the NVIDIA driver, for firmwares whose GPU sensor
    is wrong (e.g. stuck at 3 °C on the Dell G15 5515).

    nvidia-smi is only called while the GPU is already awake, never more than
    once every NVIDIA_INTERVAL_S, so it doesn't keep an idle dGPU powered on.
    """

    def __init__(self):
        self.dev = None
        self.next_find = float("-inf")
        self.last_query = float("-inf")
        self.value = None
        self.failing = False

    def get(self, now):
        if self.dev is None:
            if now < self.next_find:
                return None
            self.next_find = now + NVIDIA_FIND_EVERY_S
            self.dev = c.find_nvidia_gpu()
            if self.dev is None:
                return None
            log(f"NVIDIA GPU at {os.path.basename(self.dev)}: reading its temperature "
                "from the driver while it is awake")
        if not c.gpu_is_awake(self.dev):
            self.value = None          # asleep: it's cool, and asking would wake it
            self.last_query = float("-inf")
            return None
        if now - self.last_query >= NVIDIA_INTERVAL_S:
            self.last_query = now
            self.value = c.read_nvidia_temp(self.dev)
            if self.value is None and not self.failing:
                log("could not read the GPU temperature with nvidia-smi; "
                    "using the firmware sensor")
                self.failing = True
            elif self.value is not None and self.failing:
                log("nvidia-smi works again")
                self.failing = False
        return self.value


class FanState:
    def __init__(self):
        self.ref_temp = None
        self.pct = 0.0


class Daemon:
    def __init__(self, config_path=None):
        self.config_path = config_path or c.CONFIG_PATH
        self.hwmon = None
        self.profile_dir = None
        self.fan_ids = []
        self.cfg = c.sanitize_config(None)
        self.cfg_key = _UNSET
        self.cfg_error = None
        self.original_profile = None   # last profile chosen by someone else
        self.applied_profile = None    # profile we wrote ourselves
        self.fans = {fan: FanState() for fan in c.FANS}
        self.last_write_time = {}
        self.last_error = {}
        self.tick_error = None
        self.profile_error = None
        self.status_error = None
        self.nvidia = NvidiaTemp()
        self.stuck = StuckDetector()
        self.kicks = 0
        self.last_kick = float("-inf")
        self.paused_until = None
        self.reset_request = None      # last seen config["reset_request"]
        self.grace_until = float("-inf")
        self.clock = time.monotonic   # overridable in tests
        self.sleep = time.sleep
        self.running = True

    # -- discovery ---------------------------------------------------------

    def discover(self):
        self.hwmon = c.find_hwmon()
        self.profile_dir = c.find_profile_dir()
        if not self.hwmon:
            self.fan_ids = []
            return False
        self.fan_ids = [f for f in c.FANS
                        if os.path.exists(os.path.join(self.hwmon, f"fan{f}_boost"))]
        return bool(self.fan_ids)

    def check_hwmon(self):
        """Rediscover if the hwmon vanished (e.g. the driver was reloaded)."""
        try:
            if (c.read_str(os.path.join(self.hwmon, "name")) == c.HWMON_NAME
                    and all(os.path.exists(os.path.join(self.hwmon, f"fan{f}_boost"))
                            for f in self.fan_ids)):
                return
        except OSError:
            pass
        old = self.hwmon
        if not self.discover():
            raise HwmonGone(f"{old} disappeared and alienware_wmi was not found again")
        log(f"hwmon moved: {old} -> {self.hwmon}")
        self.last_write_time.clear()

    # -- config ------------------------------------------------------------

    def reload_config_if_changed(self):
        """Return True if a new config was loaded (or the file vanished)."""
        try:
            st = os.lstat(self.config_path)
            key = (st.st_ino, st.st_mtime_ns, st.st_size)
        except FileNotFoundError:
            key = None
        except OSError as e:
            key = ("error", str(e))
        if key == self.cfg_key:
            return False
        self.cfg_key = key
        if key is None:
            self.cfg = c.sanitize_config(None)
            log(f"{self.config_path} does not exist; using the default curve")
            return True
        try:
            self.cfg = c.load_config(self.config_path)
        except Exception as e:  # noqa: BLE001 - never let a bad file kill the daemon
            # Keep the previous config; maybe the file is mid-write.
            msg = f"{e.__class__.__name__}: {e}"
            if msg != self.cfg_error:
                log(f"could not read config ({msg}); keeping the previous one")
            self.cfg_error = msg
            self.cfg_key = _UNSET  # retry next tick
            return False
        self.cfg_error = None
        log(f"config loaded: enabled={self.cfg['enabled']} "
            f"custom_profile={self.cfg['set_custom_profile']} "
            f"curves={ {k: v['curve'] for k, v in self.cfg['fans'].items()} }")
        return True

    def apply_config(self):
        """React to a (re)loaded config."""
        if not self.cfg["enabled"]:
            self.release()
            log("control disabled: fans are back on BIOS control")
        elif self.cfg["set_custom_profile"]:
            self.ensure_custom_profile()
        else:
            self.restore_profile()

    # -- platform profile ---------------------------------------------------

    def _profile_path(self, attr):
        if not self.profile_dir or not os.path.isdir(self.profile_dir):
            self.profile_dir = c.find_profile_dir()  # may show up late / move
        return os.path.join(self.profile_dir, attr) if self.profile_dir else None

    def _profile_problem(self, msg):
        """Log a profile error once (this runs every tick)."""
        if msg != self.profile_error:
            log(msg)
            self.profile_error = msg

    def current_profile(self):
        path = self._profile_path("profile")
        if not path:
            return None
        try:
            return c.read_str(path)
        except OSError:
            return None

    def set_profile(self, name):
        path = self._profile_path("choices")
        if not path:
            return False
        try:
            choices = c.read_str(path).split()
            if name not in choices:
                self._profile_problem(f"thermal profile '{name}' is not available "
                                      f"(choices: {' '.join(choices)})")
                return False
            write_str(self._profile_path("profile"), name)
            self.profile_error = None
            return True
        except OSError as e:
            self._profile_problem(f"could not switch thermal profile to {name}: {e}")
            return False

    # The profile we replaced is persisted so it can still be restored after
    # a crash / SIGKILL (otherwise the next start would see "custom" and
    # treat it as the user's own choice).

    def _state_file(self):
        return os.path.join(STATE_DIR, "original_profile") if STATE_DIR else None

    def save_original_profile(self):
        path = self._state_file()
        if not path:
            return
        try:
            if self.original_profile:
                write_str(path, self.original_profile)
            elif os.path.exists(path):
                os.unlink(path)
        except OSError as e:
            log(f"could not persist the original thermal profile: {e}")

    def load_original_profile(self):
        """If a previous instance died while 'custom' was active, adopt its state."""
        path = self._state_file()
        try:
            saved = c.read_str(path) if path else ""
        except OSError:
            saved = ""
        if saved and saved != "custom" and self.current_profile() == "custom":
            self.original_profile = saved
            self.applied_profile = "custom"
            log(f"recovered state from a previous run: original profile was '{saved}'")

    def ensure_custom_profile(self):
        """Keep the 'custom' profile, re-applying it if someone changed it.

        power-profiles-daemon (GNOME power mode), a PPD restart or a resume
        can overwrite it; without 'custom' the boost may be ignored.
        """
        cur = self.current_profile()
        if cur is None or cur == "custom":
            return
        if self.set_profile("custom"):
            if self.applied_profile is not None:
                log(f"thermal profile was changed to '{cur}' by someone else; "
                    "re-applying custom")
            else:
                log(f"thermal profile: {cur} -> custom")
            # Restore to the most recent profile chosen outside of us.
            self.original_profile = cur
            self.applied_profile = "custom"
            self.save_original_profile()

    def restore_profile(self):
        """Go back to the original profile, unless the user changed it since."""
        if self.original_profile and self.current_profile() == self.applied_profile:
            if self.set_profile(self.original_profile):
                log(f"thermal profile restored: {self.original_profile}")
        self.original_profile = None
        self.applied_profile = None
        self.save_original_profile()

    # -- fan control ---------------------------------------------------------

    def write_boost(self, fan, boost, force=False):
        path = os.path.join(self.hwmon, f"fan{fan}_boost")
        now = time.monotonic()
        try:
            current = c.read_int(path)
        except (OSError, ValueError):
            current = None
        stale = now - self.last_write_time.get(fan, float("-inf")) > REWRITE_EVERY_S
        if not force and current == boost and not stale:
            return
        try:
            write_str(path, boost)
            self.last_write_time[fan] = now
            if self.last_error.pop(fan, None):
                log(f"writing fan{fan}_boost works again")
        except OSError as e:
            if str(e) != self.last_error.get(fan):
                log(f"could not write {path}: {e}")
                self.last_error[fan] = str(e)

    def compute_pct(self, fan, temps):
        fcfg = self.cfg["fans"][fan]
        st = self.fans[fan]
        t = c.sensor_temp(temps, fcfg["sensor"])
        if t is None:
            # No temperature at all -> fail safe, full speed.
            st.ref_temp = None
            st.pct = 100.0
            return st.pct
        hyst = self.cfg["hysteresis"]
        if st.ref_temp is None or t > st.ref_temp:
            st.ref_temp = t
        elif t < st.ref_temp - hyst:
            st.ref_temp = t + hyst
        target = c.interpolate(fcfg["curve"], st.ref_temp)
        if target >= st.pct:
            st.pct = target
        else:
            st.pct = max(target, st.pct - DOWN_STEP_PCT)
        return st.pct

    def tick(self):
        self.check_hwmon()
        now = self.clock()
        changed = self.reload_config_if_changed()
        if self.paused_until is not None:
            if now < self.paused_until and not changed:
                temps, gpu_source = self.read_temps()   # BIOS is in charge
                self.write_status(temps, gpu_source, {})
                return
            log("watchdog: resuming fan control")
            self.paused_until = None
            self.kicks = 0
            self.stuck.reset()
            changed = True
        if changed:
            self.apply_config()
            self.check_manual_reset()
        elif self.cfg["enabled"] and self.cfg["set_custom_profile"]:
            self.ensure_custom_profile()
        temps, gpu_source = self.read_temps()
        targets = {}
        if self.cfg["enabled"]:
            stuck = []
            for fan in self.fan_ids:
                targets[fan] = self.compute_pct(fan, temps)
                boost = c.pct_to_boost(targets[fan])
                self.write_boost(fan, boost)
                info = c.read_fan(self.hwmon, fan)
                rpm = info["rpm"]
                if now < self.grace_until:
                    self.stuck.reset()
                elif self.stuck.observe(now, fan, boost, rpm, info["max"]):
                    stuck.append((fan, rpm, boost))
            if stuck:
                self.handle_stuck(now, stuck)
            elif self.kicks and now - self.last_kick >= KICK_FORGET_S:
                self.kicks = 0
        self.write_status(temps, gpu_source, targets)

    # -- watchdog ---------------------------------------------------------------

    def handle_stuck(self, now, stuck):
        if now - self.last_kick < KICK_COOLDOWN_S:
            return
        desc = ", ".join(f"fan{f} at {rpm} RPM with boost {b}" for f, rpm, b in stuck)
        if self.kicks >= MAX_KICKS:
            log(f"watchdog: fans still frozen after {MAX_KICKS} resets ({desc}); "
                f"handing control back to the BIOS for {PAUSE_S / 60:.0f} minutes")
            self.release()
            self.paused_until = now + PAUSE_S
            self.stuck.reset()
            return
        self.kicks += 1
        self.last_kick = now
        log(f"watchdog: RPM frozen for {STUCK_WINDOW_S:.0f} s ({desc}); "
            f"resetting the firmware fan control (attempt {self.kicks}/{MAX_KICKS})")
        self.kick()
        self.stuck.reset()

    def check_manual_reset(self):
        """The app's "Reset" button bumps reset_request in the config."""
        req = self.cfg["reset_request"]
        if self.reset_request is not None and req != self.reset_request:
            log("manual reset requested: resetting the firmware fan control")
            self.kick()
            self.stuck.reset()
        self.reset_request = req

    def kick(self):
        """Un-stick the firmware: boost 0, switch to another thermal profile for
        a moment, then come back (what stopping/starting the service does)."""
        cur = self.current_profile()
        for fan in self.fan_ids:
            self.write_boost(fan, 0, force=True)
        alt = None
        if cur is not None:
            try:
                choices = c.read_str(self._profile_path("choices")).split()
            except (OSError, TypeError):
                choices = []
            options = [self.original_profile, "performance", "balanced"] + choices
            alt = next((p for p in options if p and p != cur and p in choices), None)
        if alt and self.set_profile(alt):
            self.sleep(KICK_SETTLE_S)
            self.set_profile(cur)
        else:
            self.sleep(KICK_SETTLE_S)
        self.last_write_time.clear()   # rewrite the boost on the next tick
        self.grace_until = self.clock() + KICK_GRACE_S

    def read_temps(self):
        """CPU/GPU temperatures plus where the GPU one came from."""
        temps = c.read_temps(self.hwmon)
        source = "firmware" if temps["gpu"] is not None else None
        if self.cfg["gpu_temp_source"] == "auto":
            nv = self.nvidia.get(time.monotonic())
            if nv is not None:
                temps["gpu"], source = nv, "nvidia"
        return temps, source

    def write_status(self, temps, gpu_source, targets):
        """Publish what the daemon sees, for the app (/run/g15-fan is root-owned)."""
        status = {
            "updated": time.time(),
            "enabled": self.cfg["enabled"],
            "temps": temps,
            "gpu_source": gpu_source,
            "targets": {k: round(v, 1) for k, v in targets.items()},
            "watchdog": {"resets": self.kicks, "paused": self.paused_until is not None},
        }
        path = c.STATUS_PATH
        tmp = f"{path}.tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(status, f)
            os.chmod(tmp, 0o644)
            os.replace(tmp, path)
            self.status_error = None
        except OSError as e:
            if str(e) != self.status_error:
                log(f"could not write {path}: {e}")
            self.status_error = str(e)

    def release(self):
        """Hand control back to the firmware."""
        for fan in self.fan_ids:
            self.write_boost(fan, 0, force=True)
            self.fans[fan] = FanState()
        self.restore_profile()

    # -- main loop -------------------------------------------------------------

    def stop(self, *_):
        self.running = False

    def run(self):
        # Install handlers first so an early SIGTERM still reaches release().
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        if os.geteuid() != 0 and "G15FAN_SYSFS" not in os.environ:
            log("must run as root (use the service: sudo systemctl start g15-fan)")
            return 1
        if not self.discover():
            log("hwmon 'alienware_wmi' with fanN_boost not found. "
                "This needs the alienware-wmi kernel driver (Linux >= 6.15).")
            return 1
        log(f"hwmon: {self.hwmon}  profile: {self.profile_dir}  fans: {self.fan_ids}")
        code = 0
        try:
            self.load_original_profile()
            self.reload_config_if_changed()
            self.reset_request = self.cfg["reset_request"]  # not a request
            # Also covers enabled=false at startup: clears any stale boost
            # left behind by a previous instance that was killed.
            self.apply_config()
            while self.running:
                try:
                    self.tick()
                    self.tick_error = None
                except HwmonGone:
                    raise
                except Exception as e:  # noqa: BLE001 - keep controlling the fans
                    msg = f"{e.__class__.__name__}: {e}"
                    if msg != self.tick_error:
                        log(f"error in control loop: {msg}")
                    self.tick_error = msg
                # Sleep in small slices so SIGTERM is handled quickly.
                deadline = time.monotonic() + self.cfg["interval"]
                while self.running and time.monotonic() < deadline:
                    time.sleep(min(0.25, max(0.0, deadline - time.monotonic())))
        except HwmonGone as e:
            log(str(e))
            code = 1  # let systemd restart us once the driver is back
        finally:
            self.release()
            log("daemon stopped; fans handed back to the BIOS")
        return code


def main():
    return Daemon().run()


if __name__ == "__main__":
    sys.exit(main())
