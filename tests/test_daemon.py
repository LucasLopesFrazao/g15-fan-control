"""Tests against a fake sysfs tree. Run: python3 -m unittest discover -s tests"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)


def put(path, value):
    with open(path, "w") as f:
        f.write(f"{value}\n")


def get(path):
    with open(path) as f:
        return f.read().strip()


def make_sysfs(base, profile="balanced", cpu=62000, gpu=55000, hwmon="hwmon6"):
    hw = os.path.join(base, "class/hwmon", hwmon)
    os.makedirs(hw)
    files = {
        "name": "alienware_wmi", "temp1_label": "CPU", "temp1_input": cpu,
        "temp2_label": "GPU", "temp2_input": gpu,
        "fan1_label": "CPU Fan", "fan1_input": 2000, "fan1_max": 5000, "fan1_boost": 0,
        "fan2_label": "GPU Fan", "fan2_input": 1900, "fan2_max": 4700, "fan2_boost": 0,
    }
    for k, v in files.items():
        put(os.path.join(hw, k), v)
    other = os.path.join(base, "class/hwmon/hwmon5")
    if not os.path.isdir(other):
        os.makedirs(other)
        put(os.path.join(other, "name"), "k10temp")
    pp = os.path.join(base, "class/platform-profile/platform-profile-0")
    if not os.path.isdir(pp):
        os.makedirs(pp)
        put(os.path.join(pp, "name"), "alienware-wmi")
        put(os.path.join(pp, "choices"), "balanced performance custom")
        put(os.path.join(pp, "profile"), profile)
    return hw, pp


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.sys = os.path.join(self.tmp, "sys")
        self.hw, self.pp = make_sysfs(self.sys)
        self.cfg_path = os.path.join(self.tmp, "config.json")
        os.environ["G15FAN_SYSFS"] = self.sys
        os.environ["G15FAN_CONFIG"] = self.cfg_path
        self.state = os.path.join(self.tmp, "state")
        os.makedirs(self.state)
        os.environ["G15FAN_STATE"] = self.state
        self.status_path = os.path.join(self.tmp, "status.json")
        os.environ["G15FAN_STATUS"] = self.status_path
        # Fake nvidia-smi: prints the number in smi_temp, logs each call to smi_calls.
        self.smi = os.path.join(self.tmp, "nvidia-smi")
        with open(self.smi, "w") as f:
            f.write("#!/bin/sh\n"
                    f"echo call >> '{self.tmp}/smi_calls'\n"
                    f"[ -f '{self.tmp}/smi_fail' ] && exit 9\n"
                    f"cat '{self.tmp}/smi_temp'\n")
        os.chmod(self.smi, 0o755)
        put(os.path.join(self.tmp, "smi_temp"), 41)
        os.environ["G15FAN_NVIDIA_SMI"] = self.smi
        for m in [m for m in sys.modules if m.startswith("g15fan")]:
            del sys.modules[m]
        from g15fan import common, daemon
        self.c, self.d = common, daemon
        self.logs = []
        self.d.log = self.logs.append  # keep test output quiet, but inspectable

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def boost(self, fan):
        return get(os.path.join(self.hw, f"fan{fan}_boost"))

    def profile(self):
        return get(os.path.join(self.pp, "profile"))

    def wr(self, name, value):
        put(os.path.join(self.hw, name), value)

    def write_cfg(self, cfg):
        with open(self.cfg_path, "w") as f:
            json.dump(cfg, f)
        st = os.stat(self.cfg_path)
        os.utime(self.cfg_path, ns=(st.st_atime_ns, st.st_mtime_ns + 10**9))

    def start(self):
        """Same startup sequence as Daemon.run(), without the loop."""
        dm = self.d.Daemon(self.cfg_path)
        self.assertTrue(dm.discover())
        dm.reload_config_if_changed()
        dm.apply_config()
        return dm


class TestCommon(Base):
    def test_interpolate(self):
        curve = [[40, 0], [60, 50], [80, 100]]
        self.assertEqual(self.c.interpolate(curve, 30), 0)
        self.assertEqual(self.c.interpolate(curve, 50), 25)
        self.assertEqual(self.c.interpolate(curve, 70), 75)
        self.assertEqual(self.c.interpolate(curve, 95), 100)

    def test_boost_mapping(self):
        self.assertEqual(self.c.pct_to_boost(0), 0)
        self.assertEqual(self.c.pct_to_boost(100), 255)
        self.assertEqual(self.c.pct_to_boost(150), 255)
        self.assertEqual(self.c.pct_to_boost(-5), 0)

    def test_sanitize_rejects_garbage(self):
        cfg = self.c.sanitize_config({
            "enabled": "yes", "interval": 0.01, "hysteresis": True,
            "fans": {"1": {"sensor": "rm -rf", "curve": [[200, 999], [10, -5], [10, 30]]},
                     "2": {"curve": "nope"}}})
        self.assertTrue(cfg["enabled"])
        self.assertEqual(cfg["interval"], 0.5)
        self.assertEqual(cfg["hysteresis"], 3)
        self.assertEqual(cfg["fans"]["1"]["sensor"], "cpu")
        self.assertEqual(cfg["fans"]["1"]["curve"], [[20, 30], [100, 100]])
        self.assertEqual(cfg["fans"]["2"]["curve"], self.c.DEFAULT_CONFIG["fans"]["2"]["curve"])

    def test_nan_inf_and_huge_numbers(self):
        default = self.c.DEFAULT_CONFIG["fans"]["1"]["curve"]
        cfg = self.c.sanitize_config({"fans": {"1": {"curve": [[float("nan"), 10]]}}})
        self.assertEqual(cfg["fans"]["1"]["curve"], default)
        cfg = self.c.sanitize_config({"interval": float("nan"), "hysteresis": float("inf"),
                                      "fans": {"1": {"curve": [[10 ** 400, 10 ** 400]]}}})
        self.assertEqual(cfg["interval"], 2.0)
        self.assertEqual(cfg["hysteresis"], 15)
        self.assertEqual(cfg["fans"]["1"]["curve"], [[100, 100]])

    def test_load_rejects_deep_nesting(self):
        with open(self.cfg_path, "w") as f:
            f.write("[" * 100000)
        with self.assertRaises(ValueError):
            self.c.load_config(self.cfg_path)

    def test_load_refuses_symlink(self):
        real = os.path.join(self.tmp, "real.json")
        self.c.save_config(self.c.DEFAULT_CONFIG, real)
        os.symlink(real, self.cfg_path)
        with self.assertRaises(OSError):
            self.c.load_config(self.cfg_path)

    def test_load_does_not_block_on_fifo(self):
        os.mkfifo(self.cfg_path)
        result = []
        t = threading.Thread(target=lambda: result.append(self._try_load()), daemon=True)
        t.start()
        t.join(2)
        self.assertFalse(t.is_alive(), "load_config blocked on a FIFO")
        self.assertIsInstance(result[0], ValueError)

    def _try_load(self):
        try:
            self.c.load_config(self.cfg_path)
        except Exception as e:  # noqa: BLE001
            return e
        return None

    def test_load_rejects_huge_file(self):
        with open(self.cfg_path, "w") as f:
            f.write(" " * (self.c.MAX_CONFIG_BYTES + 10))
        with self.assertRaises(ValueError):
            self.c.load_config(self.cfg_path)

    def test_save_in_place_and_refuses_symlink(self):
        self.c.save_config(self.c.DEFAULT_CONFIG, self.cfg_path)
        self.assertEqual(self.c.load_config(self.cfg_path), self.c.DEFAULT_CONFIG)
        self.assertNotIn("config.json.tmp", " ".join(os.listdir(self.tmp)))
        victim = os.path.join(self.tmp, "victim")
        put(victim, "keep")
        link = os.path.join(self.tmp, "link.json")
        os.symlink(victim, link)
        with self.assertRaises(OSError):
            self.c.save_config(self.c.DEFAULT_CONFIG, link)
        self.assertEqual(get(victim), "keep")

    def test_sensor_fallback(self):
        self.assertEqual(self.c.sensor_temp({"cpu": None, "gpu": 50.0}, "cpu"), 50.0)
        self.assertIsNone(self.c.sensor_temp({"cpu": None, "gpu": None}, "max"))


class TestDaemon(Base):
    CURVE = [[40, 0], [80, 100]]

    def test_applies_curve_and_custom_profile(self):
        self.write_cfg({"fans": {"1": {"sensor": "cpu", "curve": self.CURVE},
                                 "2": {"sensor": "gpu", "curve": self.CURVE}}})
        dm = self.start()
        dm.tick()
        self.assertEqual(self.profile(), "custom")
        # CPU 62°C -> 55% -> 140 ; GPU 55°C -> 37.5% -> 96
        self.assertEqual(self.boost(1), "140")
        self.assertEqual(self.boost(2), "96")

    def test_missing_config_uses_defaults_and_sets_custom(self):
        dm = self.start()
        dm.tick()
        self.assertEqual(self.profile(), "custom")
        self.assertNotEqual(self.boost(1), "0")

    def test_hysteresis_and_smooth_ramp_down(self):
        self.write_cfg({"hysteresis": 3, "fans": {"1": {"sensor": "cpu", "curve": self.CURVE}}})
        dm = self.start()
        self.wr("temp1_input", 80000); dm.tick()
        self.assertEqual(dm.fans["1"].pct, 100)
        self.wr("temp1_input", 78000); dm.tick()      # within hysteresis: no change
        self.assertEqual(dm.fans["1"].pct, 100)
        self.wr("temp1_input", 50000); dm.tick()      # big drop: ramps down 5%/tick
        self.assertEqual(dm.fans["1"].pct, 95)
        for _ in range(30):
            dm.tick()
        self.assertAlmostEqual(dm.fans["1"].pct, 32.5)  # curve(50+3)
        self.wr("temp1_input", 90000); dm.tick()      # going up is immediate
        self.assertEqual(dm.fans["1"].pct, 100)

    def test_no_temperature_is_fail_safe_full_speed(self):
        dm = self.start()
        self.wr("temp1_input", 0); self.wr("temp2_input", 0)
        dm.tick()
        self.assertEqual(self.boost(1), "255")
        self.assertEqual(self.boost(2), "255")

    def test_rewrites_if_firmware_resets_boost(self):
        dm = self.start()
        dm.tick()
        want = self.boost(1)
        self.wr("fan1_boost", 0)   # e.g. after suspend/resume
        dm.tick()
        self.assertEqual(self.boost(1), want)

    def test_disable_releases_and_restores_profile(self):
        dm = self.start()
        dm.tick()
        self.write_cfg({"enabled": False})
        dm.tick()
        self.assertEqual(self.boost(1), "0")
        self.assertEqual(self.boost(2), "0")
        self.assertEqual(self.profile(), "balanced")
        self.wr("fan1_boost", 7); dm.tick()          # disabled: hands off
        self.assertEqual(self.boost(1), "7")
        self.write_cfg({"enabled": True}); dm.tick()  # re-enable
        self.assertEqual(self.profile(), "custom")

    def test_disabled_at_startup_clears_stale_boost(self):
        self.write_cfg({"enabled": False})
        self.wr("fan1_boost", 255)   # left behind by a killed instance
        dm = self.start()
        dm.tick()
        self.assertEqual(self.boost(1), "0")
        self.assertEqual(self.profile(), "balanced")

    def test_reasserts_custom_after_external_change(self):
        dm = self.start()
        dm.tick()
        put(os.path.join(self.pp, "profile"), "performance")   # GNOME power mode
        dm.tick()
        self.assertEqual(self.profile(), "custom")
        dm.release()   # service stop restores the user's latest choice
        self.assertEqual(self.profile(), "performance")
        self.assertEqual(self.boost(1), "0")

    def test_turning_custom_toggle_off_restores_profile(self):
        dm = self.start()
        dm.tick()
        self.assertEqual(self.profile(), "custom")
        self.write_cfg({"set_custom_profile": False})
        dm.tick()
        self.assertEqual(self.profile(), "balanced")
        put(os.path.join(self.pp, "profile"), "performance")
        dm.tick()
        self.assertEqual(self.profile(), "performance")    # not fighting anymore

    def test_already_custom_at_startup_is_left_alone(self):
        put(os.path.join(self.pp, "profile"), "custom")
        dm = self.start()
        dm.tick()
        dm.release()
        self.assertEqual(self.profile(), "custom")

    def test_broken_config_keeps_previous(self):
        self.write_cfg({"fans": {"1": {"curve": [[40, 100], [80, 100]]}}})
        dm = self.start(); dm.tick()
        with open(self.cfg_path, "w") as f:
            f.write("{ broken")
        dm.tick()
        self.assertEqual(dm.cfg["fans"]["1"]["curve"], [[40, 100], [80, 100]])
        self.assertEqual(self.boost(1), "255")
        self.write_cfg({"fans": {"1": {"curve": [[40, 0], [80, 0]]}}})
        dm.tick()                                      # recovers once it is valid again
        self.assertEqual(dm.cfg["fans"]["1"]["curve"], [[40, 0], [80, 0]])
        for _ in range(25):                            # ramps down 5% per tick
            dm.tick()
        self.assertEqual(self.boost(1), "0")

    def test_set_custom_profile_false_leaves_profile(self):
        self.write_cfg({"set_custom_profile": False})
        dm = self.start(); dm.tick()
        self.assertEqual(self.profile(), "balanced")

    def test_hwmon_renumbered_is_rediscovered(self):
        dm = self.start(); dm.tick()
        shutil.rmtree(self.hw)
        self.hw, _ = make_sysfs(self.sys, hwmon="hwmon9")
        dm.tick()
        self.assertTrue(dm.hwmon.endswith("hwmon9"))
        self.assertNotEqual(self.boost(1), "0")

    def test_hwmon_gone_raises(self):
        dm = self.start(); dm.tick()
        shutil.rmtree(self.hw)
        with self.assertRaises(self.d.HwmonGone):
            dm.tick()


class TestRobustness(Base):
    def test_missing_custom_profile_logs_once(self):
        put(os.path.join(self.pp, "choices"), "balanced performance")
        dm = self.start()
        for _ in range(20):
            dm.tick()
        self.assertEqual(sum("not available" in m for m in self.logs), 1, self.logs)
        self.assertNotEqual(self.boost(1), "0")   # boost still applied

    def test_reused_hwmon_number_is_rediscovered(self):
        dm = self.start(); dm.tick()
        shutil.rmtree(self.hw)
        os.makedirs(self.hw)                       # hwmon6 now belongs to another driver
        put(os.path.join(self.hw, "name"), "dell_smm")
        new_hw, _ = make_sysfs(self.sys, hwmon="hwmon9")
        dm.tick()
        self.assertEqual(dm.hwmon, new_hw)
        self.assertNotEqual(get(os.path.join(new_hw, "fan1_boost")), "0")

    def test_profile_device_appearing_late(self):
        pp_parent = os.path.dirname(self.pp)
        hidden = os.path.join(self.tmp, "not-yet-registered")
        os.rename(self.pp, hidden)
        dm = self.start(); dm.tick()
        self.assertIsNone(dm.profile_dir)
        os.rename(hidden, self.pp)
        dm.tick()
        self.assertEqual(self.profile(), "custom")
        self.assertTrue(os.path.isdir(pp_parent))

    def test_profile_restored_after_crash(self):
        dm = self.start(); dm.tick()
        self.assertEqual(self.profile(), "custom")
        self.assertEqual(get(os.path.join(self.state, "original_profile")), "balanced")
        del dm                                    # simulate SIGKILL: no release()
        dm2 = self.start(); dm2.load_original_profile(); dm2.tick()
        dm2.release()
        self.assertEqual(self.profile(), "balanced")
        self.assertFalse(os.path.exists(os.path.join(self.state, "original_profile")))

    def test_state_file_ignored_if_profile_not_custom(self):
        put(os.path.join(self.state, "original_profile"), "performance")
        dm = self.d.Daemon(self.cfg_path); dm.discover()
        dm.load_original_profile()                # profile is "balanced": stale file
        self.assertIsNone(dm.original_profile)


class TestGpuTemperature(Base):
    def add_nvidia(self, status="active"):
        dev = os.path.join(self.sys, "bus/pci/devices/0000:01:00.0")
        os.makedirs(os.path.join(dev, "power"))
        put(os.path.join(dev, "vendor"), "0x10de")
        put(os.path.join(dev, "class"), "0x030000")
        put(os.path.join(dev, "power/runtime_status"), status)
        amd = os.path.join(self.sys, "bus/pci/devices/0000:05:00.0")  # iGPU, ignored
        os.makedirs(amd)
        put(os.path.join(amd, "vendor"), "0x1002")
        put(os.path.join(amd, "class"), "0x030000")
        return dev

    def smi_calls(self):
        try:
            with open(os.path.join(self.tmp, "smi_calls")) as f:
                return len(f.read().split())
        except FileNotFoundError:
            return 0

    def test_stuck_firmware_reading_falls_back_to_cpu(self):
        self.wr("temp2_input", 3000)               # what the G15 5515 reports
        self.write_cfg({"gpu_temp_source": "firmware",
                        "fans": {"2": {"sensor": "gpu", "curve": TestDaemon.CURVE}}})
        dm = self.start(); dm.tick()
        self.assertIsNone(self.c.read_temps(self.hw)["gpu"])
        self.assertEqual(self.boost(2), "140")      # follows the CPU (62 °C -> 55%)

    def test_uses_nvidia_when_awake(self):
        self.add_nvidia("active")
        self.wr("temp2_input", 3000)
        self.write_cfg({"fans": {"2": {"sensor": "gpu", "curve": TestDaemon.CURVE}}})
        put(os.path.join(self.tmp, "smi_temp"), 70)
        dm = self.start(); dm.tick()
        self.assertEqual(self.boost(2), "191")      # 70 °C -> 75%
        with open(self.status_path) as f:
            st = json.load(f)
        self.assertEqual(st["gpu_source"], "nvidia")
        self.assertEqual(st["temps"]["gpu"], 70)
        self.assertEqual(st["targets"]["2"], 75)

    def test_never_wakes_a_sleeping_gpu(self):
        dev = self.add_nvidia("suspended")
        dm = self.start()
        for _ in range(5):
            dm.tick()
        self.assertEqual(self.smi_calls(), 0)
        with open(self.status_path) as f:
            self.assertEqual(json.load(f)["gpu_source"], "firmware")
        put(os.path.join(dev, "power/runtime_status"), "active")
        dm.tick()
        self.assertEqual(self.smi_calls(), 1)

    def test_rate_limited(self):
        self.add_nvidia("active")
        nv = self.d.NvidiaTemp()
        for now in (0, 1, 5, 9.9):
            self.assertEqual(nv.get(now), 41)
        self.assertEqual(self.smi_calls(), 1)
        put(os.path.join(self.tmp, "smi_temp"), 50)
        self.assertEqual(nv.get(10), 50)
        self.assertEqual(self.smi_calls(), 2)

    def test_firmware_mode_never_calls_nvidia_smi(self):
        self.add_nvidia("active")
        self.write_cfg({"gpu_temp_source": "firmware"})
        dm = self.start()
        for _ in range(3):
            dm.tick()
        self.assertEqual(self.smi_calls(), 0)

    def test_nvidia_smi_failure_falls_back_and_logs_once(self):
        self.add_nvidia("active")
        put(os.path.join(self.tmp, "smi_fail"), 1)
        nv = self.d.NvidiaTemp()
        for now in (0, 10, 20, 30):
            self.assertIsNone(nv.get(now))
        self.assertEqual(sum("nvidia-smi" in m for m in self.logs), 1, self.logs)
        os.unlink(os.path.join(self.tmp, "smi_fail"))
        self.assertEqual(nv.get(40), 41)

    def test_implausible_nvidia_value_ignored(self):
        self.add_nvidia("active")
        put(os.path.join(self.tmp, "smi_temp"), "[N/A]")
        self.assertIsNone(self.d.NvidiaTemp().get(0))

    def test_no_nvidia_gpu(self):
        self.assertIsNone(self.d.NvidiaTemp().get(0))
        self.assertEqual(self.smi_calls(), 0)


class TestWatchdog(Base):
    """The G15 5515 firmware sometimes ignores fan boost with the RPM frozen."""

    def setUp(self):
        super().setUp()
        self.write_cfg({"fans": {"1": {"curve": [[20, 100], [100, 100]]},
                                 "2": {"curve": [[20, 100], [100, 100]]}}})
        self.now = 0.0
        self.profile_during_sleep = []
        self.dm = self.start()
        self.dm.clock = lambda: self.now
        self.dm.sleep = lambda s: self.profile_during_sleep.append(self.profile())

    def run_for(self, seconds, jitter=False):
        end = self.now + seconds
        while self.now < end:
            if jitter:   # a healthy fan: the reading always moves a little
                self.wr("fan1_input", 5000 + int(self.now) % 3 * 100)
                self.wr("fan2_input", 4700 + int(self.now) % 3 * 100)
            self.dm.tick()
            self.now += 2

    def test_detector(self):
        d = self.d.StuckDetector()
        self.assertFalse(any(d.observe(t, "1", 255, 3600) for t in range(0, 20, 2)))
        self.assertTrue(d.observe(20, "1", 255, 3600))
        self.assertFalse(d.observe(22, "1", 255, 3700))          # moved again
        self.assertFalse(d.observe(60, "1", 50, 3700))           # low boost: not judged
        self.assertFalse(d.observe(62, "1", 255, 3700))
        # A fan on a plateau near max speed is healthy, however constant.
        self.assertFalse(any(d.observe(t, "2", 255, 4800, 5000) for t in range(0, 200, 2)))
        # Frozen far below what boost 255 implies (the real G15 failure).
        self.assertFalse(d.observe(0, "3", 255, 800, 4700))
        self.assertTrue(d.observe(20, "3", 255, 800, 4700))

    def test_healthy_plateau_at_full_speed(self):
        self.wr("fan1_input", 5100)
        self.wr("fan2_input", 4700)
        self.run_for(300)
        self.assertEqual(self.dm.kicks, 0)

    def test_healthy_fans_are_left_alone(self):
        self.run_for(120, jitter=True)
        self.assertEqual(self.dm.kicks, 0)
        self.assertEqual(self.profile_during_sleep, [])

    def test_frozen_rpm_triggers_a_profile_cycle(self):
        self.run_for(24)                      # fake RPM never changes
        self.assertEqual(self.dm.kicks, 1)
        self.assertEqual(self.profile_during_sleep, ["balanced"])   # left custom...
        self.assertEqual(self.profile(), "custom")                  # ...and came back
        self.assertEqual(self.boost(1), "255")
        self.assertTrue(any("watchdog: RPM frozen" in m for m in self.logs))

    def test_zero_rpm_right_after_a_reset_is_tolerated(self):
        self.run_for(24)
        self.assertEqual(self.dm.kicks, 1)
        self.wr("fan1_input", 0); self.wr("fan2_input", 0)   # firmware re-initialising
        self.run_for(28)
        self.assertEqual(self.dm.kicks, 1)

    def test_reset_that_works_is_forgotten(self):
        self.run_for(24)
        self.assertEqual(self.dm.kicks, 1)
        self.run_for(400, jitter=True)
        self.assertEqual(self.dm.kicks, 0)

    def test_gives_up_then_retries(self):
        self.run_for(24 + 3 * 60)             # 1st reset, then one per cooldown
        self.assertEqual(self.dm.kicks, 3)
        self.run_for(60)
        self.assertIsNotNone(self.dm.paused_until)
        self.assertEqual(self.boost(1), "0")
        self.assertEqual(self.profile(), "balanced")              # BIOS in charge
        with open(self.status_path) as f:
            self.assertTrue(json.load(f)["watchdog"]["paused"])
        self.wr("fan1_boost", 0)
        self.run_for(300)                     # paused: hands off
        self.assertEqual(self.boost(1), "0")
        self.run_for(400)                     # pause over: control resumes
        self.assertEqual(self.profile(), "custom")
        self.assertEqual(self.boost(1), "255")

    def test_config_change_ends_the_pause(self):
        self.run_for(24 + 3 * 60 + 60)
        self.assertIsNotNone(self.dm.paused_until)
        self.write_cfg({"fans": {"1": {"curve": [[20, 60], [100, 60]]}}})
        self.dm.tick()
        self.assertIsNone(self.dm.paused_until)
        self.assertEqual(self.profile(), "custom")


class TestManualReset(Base):
    def setUp(self):
        super().setUp()
        self.slept = []
        self.dm = self.start()
        self.dm.reset_request = self.dm.cfg["reset_request"]   # as run() does
        self.dm.sleep = lambda s: self.slept.append(self.profile())

    def test_button_triggers_one_reset(self):
        self.dm.tick()
        self.write_cfg({"reset_request": 1798232000})
        self.dm.tick()
        self.assertEqual(self.slept, ["balanced"])
        self.assertEqual(self.profile(), "custom")
        self.dm.tick(); self.dm.tick()
        self.assertEqual(len(self.slept), 1)             # only once per press

    def test_other_config_changes_do_not_reset(self):
        self.write_cfg({"hysteresis": 5})
        self.dm.tick()
        self.assertEqual(self.slept, [])

    def test_existing_value_at_startup_is_not_a_request(self):
        self.write_cfg({"reset_request": 123})
        dm = self.start()
        dm.reset_request = dm.cfg["reset_request"]
        dm.sleep = lambda s: self.slept.append(1)
        dm.tick()
        self.assertEqual(self.slept, [])


class TestProcess(Base):
    def test_sigterm_hands_back_to_bios(self):
        env = dict(os.environ, PYTHONPATH=ROOT)
        p = subprocess.Popen([sys.executable, "-m", "g15fan.daemon"], env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        try:
            for _ in range(50):
                if self.profile() == "custom" and self.boost(1) != "0":
                    break
                threading.Event().wait(0.1)
            self.assertEqual(self.profile(), "custom")
            p.terminate()
            out, _ = p.communicate(timeout=5)
        finally:
            if p.poll() is None:
                p.kill()
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(self.boost(1), "0")
        self.assertEqual(self.boost(2), "0")
        self.assertEqual(self.profile(), "balanced")


class TestI18n(unittest.TestCase):
    def _translate(self, lang, text):
        env = dict(os.environ, PYTHONPATH=ROOT, G15FAN_LANG=lang)
        return subprocess.run(
            [sys.executable, "-c", f"from g15fan.i18n import _; print(_({text!r}))"],
            env=env, capture_output=True, text=True, check=True).stdout.strip()

    def test_portuguese_and_english(self):
        self.assertEqual(self._translate("pt_BR", "Apply"), "Aplicar")
        self.assertEqual(self._translate("en", "Apply"), "Apply")
        self.assertEqual(self._translate("de", "Apply"), "Apply")


if __name__ == "__main__":
    unittest.main()
