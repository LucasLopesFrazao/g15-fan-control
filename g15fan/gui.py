"""GTK4 / libadwaita fan curve editor for Dell G15 / Alienware (AWCC)."""

import math
import os
import subprocess
import sys
import time

import gi

from .i18n import _

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
try:
    gi.require_foreign("cairo")
except ImportError:
    sys.exit(_("Missing package python3-gi-cairo: sudo apt install python3-gi-cairo"))
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from . import common as c  # noqa: E402

APP_ID = "io.github.lucaslopesfrazao.G15FanControl"
SERVICE = "g15-fan.service"

ACCENT = (0.21, 0.52, 0.89)
LIVE = (0.90, 0.38, 0.0)


def sensor_labels():
    return {
        "cpu": _("CPU temperature"),
        "gpu": _("GPU temperature"),
        "max": _("The hotter of CPU and GPU"),
    }


# ---------------------------------------------------------------------------
# Curve editor widget
# ---------------------------------------------------------------------------

class CurveEditor(Gtk.DrawingArea):
    PAD_L, PAD_R, PAD_T, PAD_B = 44, 18, 16, 32
    HIT_RADIUS = 14

    def __init__(self, on_change):
        super().__init__()
        self.on_change = on_change
        self.points = [list(p) for p in c.PRESETS["balanced"]]
        self.live_temp = None
        self.applied_pct = None
        self.drag_idx = None
        self.hover_idx = None
        self._drag_origin = (0, 0)

        self.set_content_height(280)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_draw_func(self._draw)

        drag = Gtk.GestureDrag(button=1)
        drag.connect("drag-begin", self._drag_begin)
        drag.connect("drag-update", self._drag_update)
        drag.connect("drag-end", self._drag_end)
        self.add_controller(drag)

        click = Gtk.GestureClick(button=0)
        click.connect("pressed", self._pressed)
        self.add_controller(click)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._motion)
        motion.connect("leave", lambda *_a: self._set_hover(None))
        self.add_controller(motion)

    # -- geometry ----------------------------------------------------------

    def _plot_size(self):
        w, h = self.get_width(), self.get_height()
        return (max(1, w - self.PAD_L - self.PAD_R), max(1, h - self.PAD_T - self.PAD_B))

    def to_px(self, temp, pct):
        pw, ph = self._plot_size()
        x = self.PAD_L + (temp - c.MIN_TEMP) / (c.MAX_TEMP - c.MIN_TEMP) * pw
        y = self.PAD_T + (1 - pct / 100.0) * ph
        return x, y

    def from_px(self, x, y):
        pw, ph = self._plot_size()
        temp = c.MIN_TEMP + (x - self.PAD_L) / pw * (c.MAX_TEMP - c.MIN_TEMP)
        pct = (1 - (y - self.PAD_T) / ph) * 100
        return temp, pct

    def _hit(self, x, y):
        best, best_d = None, self.HIT_RADIUS
        for i, (t, p) in enumerate(self.points):
            px, py = self.to_px(t, p)
            d = math.hypot(px - x, py - y)
            if d <= best_d:
                best, best_d = i, d
        return best

    # -- public API ----------------------------------------------------------

    def set_points(self, points):
        self.points = [list(p) for p in points]
        self.queue_draw()

    def set_live(self, temp, applied_pct):
        self.live_temp = temp
        self.applied_pct = applied_pct
        self.queue_draw()

    # -- interaction -----------------------------------------------------------

    def _set_hover(self, idx):
        if idx != self.hover_idx:
            self.hover_idx = idx
            self.set_cursor_from_name("grab" if idx is not None else None)
            self.queue_draw()

    def _motion(self, _ctl, x, y):
        if self.drag_idx is None:
            self._set_hover(self._hit(x, y))

    def _drag_begin(self, _gesture, x, y):
        self.drag_idx = self._hit(x, y)
        self._drag_origin = (x, y)
        if self.drag_idx is not None:
            self.set_cursor_from_name("grabbing")

    def _drag_update(self, _gesture, dx, dy):
        i = self.drag_idx
        if i is None:
            return
        x0, y0 = self._drag_origin
        temp, pct = self.from_px(x0 + dx, y0 + dy)
        lo = self.points[i - 1][0] + 1 if i > 0 else c.MIN_TEMP
        hi = self.points[i + 1][0] - 1 if i < len(self.points) - 1 else c.MAX_TEMP
        temp = int(round(min(max(temp, lo), hi)))
        pct = int(round(min(max(pct, 0), 100)))
        if [temp, pct] != self.points[i]:
            self.points[i] = [temp, pct]
            self.queue_draw()
            self.on_change()

    def _drag_end(self, *_a):
        self.drag_idx = None
        self.set_cursor_from_name("grab" if self.hover_idx is not None else None)

    def _pressed(self, gesture, n_press, x, y):
        button = gesture.get_current_button()
        idx = self._hit(x, y)
        if button == 3 and idx is not None:
            if len(self.points) > 2:
                del self.points[idx]
                self.hover_idx = None
                self.queue_draw()
                self.on_change()
        elif button == 1 and n_press == 2 and idx is None:
            if len(self.points) >= c.MAX_POINTS:
                return
            temp, pct = self.from_px(x, y)
            temp = int(round(min(max(temp, c.MIN_TEMP), c.MAX_TEMP)))
            pct = int(round(min(max(pct, 0), 100)))
            if any(p[0] == temp for p in self.points):
                return
            self.points.append([temp, pct])
            self.points.sort(key=lambda p: p[0])
            self.queue_draw()
            self.on_change()

    # -- drawing ---------------------------------------------------------------

    def _draw(self, _area, cr, width, height):
        fg = self.get_color()
        fr, fgc, fb = fg.red, fg.green, fg.blue
        pw, ph = self._plot_size()
        cr.select_font_face("Sans")
        cr.set_font_size(11)

        # grid + axis labels
        cr.set_line_width(1)
        for pct in range(0, 101, 25):
            _x, y = self.to_px(c.MIN_TEMP, pct)
            cr.set_source_rgba(fr, fgc, fb, 0.12)
            cr.move_to(self.PAD_L, y + 0.5)
            cr.line_to(self.PAD_L + pw, y + 0.5)
            cr.stroke()
            cr.set_source_rgba(fr, fgc, fb, 0.6)
            label = f"{pct}%"
            ext = cr.text_extents(label)
            cr.move_to(self.PAD_L - 6 - ext.width, y + ext.height / 2)
            cr.show_text(label)
        for temp in range(c.MIN_TEMP, c.MAX_TEMP + 1, 10):
            x, _y = self.to_px(temp, 0)
            cr.set_source_rgba(fr, fgc, fb, 0.12)
            cr.move_to(x + 0.5, self.PAD_T)
            cr.line_to(x + 0.5, self.PAD_T + ph)
            cr.stroke()
            cr.set_source_rgba(fr, fgc, fb, 0.6)
            label = f"{temp}°"
            ext = cr.text_extents(label)
            cr.move_to(x - ext.width / 2, self.PAD_T + ph + 18)
            cr.show_text(label)

        if not self.points:
            return

        # full polyline, extended flat to the plot edges
        pts = [(c.MIN_TEMP, self.points[0][1])] + [tuple(p) for p in self.points] + \
              [(c.MAX_TEMP, self.points[-1][1])]
        coords = [self.to_px(t, p) for t, p in pts]

        cr.new_path()
        cr.move_to(coords[0][0], self.PAD_T + ph)
        for x, y in coords:
            cr.line_to(x, y)
        cr.line_to(coords[-1][0], self.PAD_T + ph)
        cr.close_path()
        cr.set_source_rgba(*ACCENT, 0.18)
        cr.fill()

        cr.move_to(*coords[0])
        for x, y in coords[1:]:
            cr.line_to(x, y)
        cr.set_source_rgb(*ACCENT)
        cr.set_line_width(2.5)
        cr.stroke()

        # live temperature marker
        if self.live_temp is not None:
            t = min(max(self.live_temp, c.MIN_TEMP), c.MAX_TEMP)
            x, _y = self.to_px(t, 0)
            cr.set_source_rgba(*LIVE, 0.8)
            cr.set_line_width(1.5)
            cr.set_dash([4, 4])
            cr.move_to(x, self.PAD_T)
            cr.line_to(x, self.PAD_T + ph)
            cr.stroke()
            cr.set_dash([])
            want = c.interpolate(self.points, t)
            _x, y = self.to_px(t, want)
            cr.new_path()
            cr.arc(x, y, 5, 0, 2 * math.pi)
            cr.fill()
            label = _("now {}°C · curve {}%").format(f"{self.live_temp:.0f}", f"{want:.0f}")
            ext = cr.text_extents(label)
            lx = min(max(x + 8, self.PAD_L), self.PAD_L + pw - ext.width)
            cr.move_to(lx, self.PAD_T + 12)
            cr.show_text(label)

        # control points
        for i, (t, p) in enumerate(self.points):
            x, y = self.to_px(t, p)
            active = i in (self.hover_idx, self.drag_idx)
            cr.new_path()
            cr.arc(x, y, 8 if active else 6, 0, 2 * math.pi)
            cr.set_source_rgb(1, 1, 1)
            cr.fill_preserve()
            cr.set_source_rgb(*ACCENT)
            cr.set_line_width(2.5)
            cr.stroke()
            if active:
                label = f"{t}°C · {p}%"
                ext = cr.text_extents(label)
                lx = min(max(x - ext.width / 2, self.PAD_L), self.PAD_L + pw - ext.width)
                ly = y - 14 if y - 14 > self.PAD_T + 10 else y + 24
                cr.set_source_rgba(fr, fgc, fb, 0.9)
                cr.move_to(lx, ly)
                cr.show_text(label)


# ---------------------------------------------------------------------------
# Per-fan page
# ---------------------------------------------------------------------------

class FanPage(Gtk.Box):
    def __init__(self, fan, on_change, on_copy):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        self.fan = fan
        self.on_change = on_change
        self.set_margin_top(12)

        frame = Gtk.Frame()
        frame.add_css_class("view")
        self.editor = CurveEditor(on_change)
        self.editor.set_margin_top(8)
        self.editor.set_margin_bottom(4)
        frame.set_child(self.editor)
        self.append(frame)

        hint = Gtk.Label(
            label=_("Drag the points · double-click adds · right-click removes. "
                    "0% = BIOS curve, 100% = full speed."),
            wrap=True, xalign=0)
        hint.add_css_class("dim-label")
        hint.add_css_class("caption")
        self.append(hint)

        presets = Gtk.Box(spacing=6)
        for key, label in (("quiet", _("Quiet")), ("balanced", _("Balanced")),
                           ("aggressive", _("Aggressive"))):
            b = Gtk.Button(label=label)
            b.connect("clicked", self._apply_preset, key)
            presets.append(b)
        bios = Gtk.Button(label=_("BIOS only (0%)"))
        bios.connect("clicked", self._apply_points, [[40, 0], [90, 0]])
        presets.append(bios)
        presets.append(Gtk.Box(hexpand=True))
        copy = Gtk.Button(label=_("Copy to the other fan"))
        copy.add_css_class("flat")
        copy.connect("clicked", lambda *_a: on_copy(self))
        presets.append(copy)
        self.append(presets)

        group = Adw.PreferencesGroup()
        self.sensor_row = Adw.ComboRow(title=_("Sensor that drives this fan"))
        labels = sensor_labels()
        self.sensor_row.set_model(Gtk.StringList.new([labels[s] for s in c.SENSORS]))
        self.sensor_row.connect("notify::selected", lambda *_a: on_change())
        group.add(self.sensor_row)
        self.append(group)

    def _apply_preset(self, _btn, key):
        self._apply_points(None, c.PRESETS[key])

    def _apply_points(self, _btn, points):
        self.editor.set_points(points)
        self.on_change()

    def load(self, fcfg):
        self.editor.set_points(fcfg["curve"])
        self.sensor_row.set_selected(c.SENSORS.index(fcfg["sensor"]))

    def dump(self):
        return {"sensor": c.SENSORS[self.sensor_row.get_selected()],
                "curve": [list(p) for p in self.editor.points]}


# ---------------------------------------------------------------------------
# Main window
# ---------------------------------------------------------------------------

class Window(Adw.ApplicationWindow):
    def __init__(self, app):
        super().__init__(application=app, title=_("G15 Fan Control"))
        self.set_default_size(780, 940)
        self.hwmon = c.find_hwmon()
        self.profile_dir = c.find_profile_dir()
        self.loading = False
        self.dirty = False
        self.service_state = None
        self._interval = c.DEFAULT_CONFIG["interval"]

        self.toasts = Adw.ToastOverlay()
        view = Adw.ToolbarView()
        self.toasts.set_child(view)
        self.set_content(self.toasts)

        header = Adw.HeaderBar()
        self.apply_btn = Gtk.Button(label=_("Apply"))
        self.apply_btn.add_css_class("suggested-action")
        self.apply_btn.connect("clicked", self.save)
        header.pack_end(self.apply_btn)
        self.revert_btn = Gtk.Button(icon_name="edit-undo-symbolic",
                                     tooltip_text=_("Discard changes"))
        self.revert_btn.connect("clicked", lambda *_a: self.load())
        header.pack_start(self.revert_btn)
        view.add_top_bar(header)

        self.banner = Adw.Banner()
        self.banner.connect("button-clicked", self._banner_action)
        view.add_top_bar(self.banner)

        scroll = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        view.set_content(scroll)
        clamp = Adw.Clamp(maximum_size=900)
        scroll.set_child(clamp)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        for side in ("top", "bottom", "start", "end"):
            getattr(body, f"set_margin_{side}")(18)
        clamp.set_child(body)

        # live status
        status = Adw.PreferencesGroup(title=_("Now"))
        self.status_rows = {}
        for fan in c.FANS:
            row = Adw.ActionRow(title="…", subtitle="…")
            row.add_css_class("property")
            self.status_rows[fan] = row
            status.add(row)
        self.profile_row = Adw.ActionRow(title=_("Thermal profile"), subtitle="…")
        self.profile_row.add_css_class("property")
        status.add(self.profile_row)
        self.service_row = Adw.ActionRow(title=_("Control service"), subtitle="…")
        self.service_row.add_css_class("property")
        status.add(self.service_row)
        body.append(status)

        # curves
        stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.pages = {}
        names = {"1": (_("CPU fan"), "cpu"), "2": (_("GPU fan"), "gpu")}
        for fan in c.FANS:
            page = FanPage(fan, self.mark_dirty, self.copy_curve)
            self.pages[fan] = page
            title, name = names[fan]
            stack.add_titled(page, name, title)
        switcher = Gtk.StackSwitcher(stack=stack, halign=Gtk.Align.CENTER)
        curves = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        curves.append(switcher)
        curves.append(stack)
        body.append(curves)

        # general settings
        general = Adw.PreferencesGroup(title=_("General"))
        self.enabled_row = Adw.SwitchRow(
            title=_("Control the fans"),
            subtitle=_("Off = the BIOS decides on its own, as before"))
        self.enabled_row.connect("notify::active", lambda *_a: self.mark_dirty())
        general.add(self.enabled_row)
        self.custom_row = Adw.SwitchRow(
            title=_("Use the “custom” thermal profile"),
            subtitle=_("Needed on some models for the boost to take effect. While on, it "
                       "overrides GNOME's power mode."))
        self.custom_row.connect("notify::active", lambda *_a: self.mark_dirty())
        general.add(self.custom_row)
        self.hyst_row = Adw.SpinRow.new_with_range(0, 15, 1)
        self.hyst_row.set_title(_("Hysteresis (°C)"))
        self.hyst_row.set_subtitle(
            _("How much the temperature must drop before slowing the fans down"))
        self.hyst_row.connect("notify::value", lambda *_a: self.mark_dirty())
        general.add(self.hyst_row)
        self.nvidia_row = Adw.SwitchRow(
            title=_("Read the GPU temperature from the NVIDIA driver"),
            subtitle=_("The firmware's GPU sensor can be wrong (e.g. stuck at 3 °C). "
                       "Only queried while the GPU is already awake."))
        self.nvidia_row.connect("notify::active", lambda *_a: self.mark_dirty())
        general.add(self.nvidia_row)
        reset_row = Adw.ActionRow(
            title=_("Reset the firmware fan control"),
            subtitle=_("Use it if the fans get stuck at one speed. The fans briefly "
                       "switch to another thermal profile and back."))
        reset_btn = Gtk.Button(label=_("Reset"), valign=Gtk.Align.CENTER)
        reset_btn.connect("clicked", self.request_reset)
        reset_row.add_suffix(reset_btn)
        general.add(reset_row)
        body.append(general)

        self.load()
        self.refresh_live()
        self.refresh_service()
        GLib.timeout_add(1000, self.refresh_live)
        GLib.timeout_add(4000, self.refresh_service)

    # -- config --------------------------------------------------------------

    def load(self):
        self.loading = True
        try:
            cfg = c.load_config()
        except FileNotFoundError:
            cfg = c.sanitize_config(None)
        except Exception as e:  # noqa: BLE001 - show defaults instead of crashing
            cfg = c.sanitize_config(None)
            self.toast(_("Invalid config, using defaults: {}").format(e))
        for fan in c.FANS:
            self.pages[fan].load(cfg["fans"][fan])
        self.enabled_row.set_active(cfg["enabled"])
        self.custom_row.set_active(cfg["set_custom_profile"])
        self.hyst_row.set_value(cfg["hysteresis"])
        self.nvidia_row.set_active(cfg["gpu_temp_source"] == "auto")
        self._interval = cfg["interval"]
        self._reset_request = cfg["reset_request"]
        self.loading = False
        self.set_dirty(False)

    def dump(self):
        return {
            "enabled": self.enabled_row.get_active(),
            "set_custom_profile": self.custom_row.get_active(),
            "interval": self._interval,
            "hysteresis": int(self.hyst_row.get_value()),
            "gpu_temp_source": "auto" if self.nvidia_row.get_active() else "firmware",
            "reset_request": self._reset_request,
            "fans": {fan: self.pages[fan].dump() for fan in c.FANS},
        }

    def save(self, *_a):
        cfg = self.dump()
        try:
            c.save_config(cfg)
        except (PermissionError, FileNotFoundError):
            # Config (or /etc/g15-fan) missing or not ours: take it over once.
            if not self._claim_config_with_pkexec():
                return
            try:
                c.save_config(cfg)
            except OSError as e:
                self.toast(_("Could not save: {}").format(e))
                return
        except OSError as e:
            self.toast(_("Could not save: {}").format(e))
            return
        self.set_dirty(False)
        self.toast(_("Curve applied"))

    def _claim_config_with_pkexec(self):
        """Create an empty config.json owned by the current user (as root, via
        pkexec). The content is then written as the user, so root never
        copies user-controlled data."""
        try:
            r = subprocess.run(
                ["pkexec", "install", "-D", "-m", "0644",
                 "-o", str(os.getuid()), "-g", str(os.getgid()), "/dev/null", c.CONFIG_PATH],
                capture_output=True, text=True)
        except OSError:
            r = None
        if r is None or r.returncode != 0:
            self.toast(_("No permission to save the configuration"))
            return False
        return True

    def request_reset(self, *_a):
        """Ask the daemon for a reset without applying unsaved curve edits:
        only reset_request changes in the saved config."""
        try:
            cfg = c.load_config()
        except Exception:  # noqa: BLE001 - missing/invalid: fall back to defaults
            cfg = c.sanitize_config(None)
        cfg["reset_request"] = max(int(time.time()), cfg["reset_request"] + 1)
        try:
            c.save_config(cfg)
        except OSError as e:
            self.toast(_("Could not save: {}").format(e))
            return
        self._reset_request = cfg["reset_request"]
        self.toast(_("Reset requested; the fans settle in a few seconds"))

    def copy_curve(self, src_page):
        for page in self.pages.values():
            if page is not src_page:
                page.editor.set_points(src_page.editor.points)
        self.mark_dirty()
        self.toast(_("Curve copied"))

    def mark_dirty(self):
        if not self.loading:
            self.set_dirty(True)

    def set_dirty(self, dirty):
        self.dirty = dirty
        self.apply_btn.set_sensitive(dirty)
        self.revert_btn.set_sensitive(dirty)
        self.set_title(_("G15 Fan Control") + (" •" if dirty else ""))

    # -- live data -------------------------------------------------------------

    def refresh_live(self):
        if not self.hwmon or not os.path.exists(os.path.join(self.hwmon, "name")):
            self.hwmon = c.find_hwmon()
        if not self.hwmon:
            self._show_banner(_("alienware_wmi driver not found — nothing to control."), None)
            return True
        temps, gpu_source = self._daemon_temps()
        for fan in c.FANS:
            info = c.read_fan(self.hwmon, fan)
            sensor = self.pages[fan].dump()["sensor"]
            t = c.sensor_temp(temps, sensor)
            applied = c.boost_to_pct(info["boost"]) if info["boost"] is not None else None
            # fanN_max from the firmware is not reliable (fans can exceed it),
            # so show plain RPM.
            rpm = f"{info['rpm'] if info['rpm'] is not None else '?'} RPM"
            parts = [rpm]
            if t is not None:
                parts.append(f"{t:.0f} °C" + self._temp_origin(sensor, temps, gpu_source))
            if applied is not None:
                parts.append(_("boost {}%").format(f"{applied:.0f}"))
            row = self.status_rows[fan]
            row.set_title(info["label"])
            row.set_subtitle("  ·  ".join(parts))
            self.pages[fan].editor.set_live(t, applied)

        profile = None
        if self.profile_dir:
            try:
                profile = c.read_str(os.path.join(self.profile_dir, "profile"))
            except OSError:
                pass
        self.profile_row.set_subtitle(profile or _("unavailable"))
        self._update_banner()
        return True

    def _daemon_temps(self):
        """Temperatures as the daemon sees them (it may use the NVIDIA driver
        for the GPU), falling back to the firmware sensors."""
        try:
            st = c.read_json_file(c.STATUS_PATH, 8192)
            fresh = time.time() - float(st["updated"]) <= max(6.0, 3 * self._interval)
            temps = {k: c.plausible(st["temps"].get(k)) for k in ("cpu", "gpu")}
            if fresh and isinstance(st.get("gpu_source"), (str, type(None))):
                wd = st.get("watchdog")
                self.watchdog_paused = isinstance(wd, dict) and wd.get("paused") is True
                return temps, st["gpu_source"]
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            pass
        self.watchdog_paused = False
        temps = c.read_temps(self.hwmon)
        return temps, ("firmware" if temps["gpu"] is not None else None)

    @staticmethod
    def _temp_origin(sensor, temps, gpu_source):
        uses_gpu = sensor == "gpu" or (sensor == "max" and temps["gpu"] is not None
                                       and temps["gpu"] >= (temps["cpu"] or 0))
        if sensor == "gpu" and temps["gpu"] is None:
            return " (CPU)"            # GPU sensor unusable: the fan follows the CPU
        if uses_gpu and gpu_source == "nvidia":
            return " (NVIDIA)"
        return ""

    def refresh_service(self):
        try:
            r = subprocess.run(["systemctl", "is-active", SERVICE],
                               capture_output=True, text=True, timeout=3)
            self.service_state = r.stdout.strip() or "unknown"
        except (OSError, subprocess.TimeoutExpired):
            self.service_state = "unknown"
        labels = {"active": _("running"), "inactive": _("stopped"), "failed": _("failed"),
                  "unknown": _("unknown")}
        self.service_row.set_subtitle(labels.get(self.service_state, self.service_state))
        self._update_banner()
        return True

    def _update_banner(self):
        if not self.hwmon or self.service_state is None:
            return
        if self.service_state != "active":
            self._show_banner(
                _("The {} service is not running ({}). Run install.sh or start the service.")
                .format(SERVICE, self.service_state), _("Start"))
        elif getattr(self, "watchdog_paused", False):
            self._show_banner(_("The firmware stopped responding to fan boost. The BIOS is "
                                "controlling the fans; retrying in a few minutes."), None)
        else:
            self.banner.set_revealed(False)

    def _show_banner(self, text, button):
        self.banner.set_title(text)
        self.banner.set_button_label(button)
        self.banner.set_revealed(True)

    def _banner_action(self, *_a):
        subprocess.Popen(["pkexec", "systemctl", "enable", "--now", SERVICE])
        GLib.timeout_add(3000, lambda: (self.refresh_service(), False)[1])

    def toast(self, text):
        self.toasts.add_toast(Adw.Toast(title=text, timeout=3))


class App(Adw.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID)

    def do_activate(self):
        win = self.get_active_window() or Window(self)
        win.present()


def main():
    return App().run(sys.argv)


if __name__ == "__main__":
    sys.exit(main())
