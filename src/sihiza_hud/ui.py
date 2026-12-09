from __future__ import annotations

import os
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, GLib, Gtk, Pango  # noqa: E402

try:
    gi.require_version("GtkLayerShell", "0.1")
    from gi.repository import GtkLayerShell  # noqa: E402

    HAS_LAYER_SHELL = GtkLayerShell.is_supported()
except Exception:
    GtkLayerShell = None
    HAS_LAYER_SHELL = False

try:
    gi.require_version("AyatanaAppIndicator3", "0.1")
    from gi.repository import AyatanaAppIndicator3  # noqa: E402

    HAS_INDICATOR = True
except Exception:
    AyatanaAppIndicator3 = None
    HAS_INDICATOR = False

from . import __app_name__, __version__  # noqa: E402
from .alerts import SEVERITY_COLORS, SOUND_CATALOG, AlertEngine, AlertItem  # noqa: E402
from .collectors import (  # noqa: E402
    check_http,
    check_service_active,
    collect_cloud_concurrent,
    dir_size_mb,
    disk_summary,
    discover_host_items,
    discover_local_services_and_disks,
    fmt_rate,
    get_local_ip,
    inspect_network_ss,
    read_cpu_sample,
    read_cpu_temp,
    read_gpu_info,
    read_mem,
    read_net_bytes,
    system_diagnostics,
)
from .config import PERF_PRESETS, SECTIONS_ORDER, ConfigStore  # noqa: E402
from .i18n import Translator  # noqa: E402


def _zbx():
    from . import zabbix_io

    return zabbix_io


def _rgba_css(hex_color: str, alpha: float) -> str:
    c = Gdk.RGBA()
    if not c.parse(hex_color):
        c.parse("#58a6ff")
    r, g, b = int(c.red * 255), int(c.green * 255), int(c.blue * 255)
    return f"rgba({r}, {g}, {b}, {alpha:.2f})"


def _find_icon_name_or_path(tray: bool = False) -> tuple[str, str | None]:
    here = Path(__file__).resolve().parent
    names = ["sihiza-hud-tray", "sihiza-hud"] if tray else ["sihiza-hud"]
    candidates = [
        here.parent.parent / "assets",
        Path.home() / ".local" / "share" / "icons" / "hicolor" / "scalable" / "apps",
        Path("/usr/share/icons/hicolor/scalable/apps"),
    ]
    for nm in names:
        for d in candidates:
            if (d / f"{nm}.svg").is_file():
                return nm, str(d)
    return "utilities-system-monitor", None


def _apply_window_icon(win: Gtk.Window) -> None:
    nm, theme_dir = _find_icon_name_or_path(tray=False)
    if theme_dir:
        svg = os.path.join(theme_dir, f"{nm}.svg")
        if os.path.isfile(svg):
            try:
                win.set_icon_from_file(svg)
                return
            except Exception:
                pass
    win.set_icon_name(nm)


class KVRow(Gtk.Box):
    def __init__(
        self,
        key_text: str,
        val_text: str = "-",
        accent: str = "#e6edf3",
        is_markup: bool = False,
    ):
        super().__init__(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        self.get_style_context().add_class("kv-row")
        self.key_lbl = Gtk.Label(label=key_text)
        self.key_lbl.set_xalign(0.0)
        self.key_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.key_lbl.get_style_context().add_class("kv-key")

        self.val_lbl = Gtk.Label()
        self.val_lbl.set_xalign(1.0)
        self.val_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.val_lbl.get_style_context().add_class("kv-val")

        self.pack_start(self.key_lbl, True, True, 0)
        self.pack_end(self.val_lbl, False, False, 0)

        self._last_val: str | None = None
        self._last_accent: str | None = None
        self.set_value(val_text, accent, is_markup)

    def set_value(self, val_text: str, accent: str = "#e6edf3", is_markup: bool = False) -> None:
        if val_text == self._last_val and accent == self._last_accent:
            return
        self._last_val = val_text
        self._last_accent = accent
        if is_markup:
            self.val_lbl.set_markup(val_text)
        else:
            escaped = GLib.markup_escape_text(val_text)
            self.val_lbl.set_markup(f'<span foreground="{accent}">{escaped}</span>')


class ExpandableEndpoint(Gtk.Box):
    def __init__(
        self,
        title: str,
        badge: str,
        ok: bool,
        details: list[tuple[str, str, bool]],
        url: str = "",
    ):
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self.get_style_context().add_class("ep-box")
        self._expanded = False

        header_btn = Gtk.Button()
        header_btn.set_relief(Gtk.ReliefStyle.NONE)
        header_btn.get_style_context().add_class("ep-btn")

        hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dot_color = SEVERITY_COLORS["ok"] if ok else SEVERITY_COLORS["disaster"]
        dot = Gtk.Label()
        dot.set_markup(f'<span foreground="{dot_color}">●</span>')

        self.arrow = Gtk.Label(label="▸")
        self.arrow.get_style_context().add_class("muted")

        lbl = Gtk.Label(label=title)
        lbl.set_xalign(0.0)
        lbl.set_ellipsize(Pango.EllipsizeMode.END)

        badge_lbl = Gtk.Label(label=badge)
        badge_lbl.set_xalign(1.0)
        badge_lbl.get_style_context().add_class("kv-val")

        hbox.pack_start(dot, False, False, 0)
        hbox.pack_start(self.arrow, False, False, 0)
        hbox.pack_start(lbl, True, True, 0)
        hbox.pack_end(badge_lbl, False, False, 0)
        header_btn.add(hbox)

        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.SLIDE_DOWN)
        self.revealer.set_transition_duration(140)

        det_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        det_box.get_style_context().add_class("ep-details")
        if url:
            u_btn = Gtk.Button(label=url)
            u_btn.set_relief(Gtk.ReliefStyle.NONE)
            u_btn.get_style_context().add_class("link-btn")
            u_btn.connect("clicked", lambda *_: webbrowser.open(url))
            det_box.pack_start(u_btn, False, False, 0)

        for k, v, is_markup in details:
            det_box.pack_start(KVRow(f"  {k}", str(v), is_markup=bool(is_markup)), False, False, 0)

        self.revealer.add(det_box)
        header_btn.connect("clicked", self._toggle)

        self.pack_start(header_btn, False, False, 0)
        self.pack_start(self.revealer, False, False, 0)

    def _toggle(self, *_args) -> None:
        self._expanded = not self._expanded
        self.revealer.set_reveal_child(self._expanded)
        self.arrow.set_text("▾" if self._expanded else "▸")


def _default_pos_for(window_key: str, width: int = 355) -> dict[str, int]:
    mon_w = 1920
    disp = Gdk.Display.get_default()
    if disp:
        mon = disp.get_primary_monitor() or disp.get_monitor(0)
        if mon:
            mon_w = mon.get_geometry().width
    col1_x = max(20, mon_w - width - 20)
    col2_x = max(20, col1_x - max(290, width - 20) - 16)
    layout = {
        "unified": {"x": col1_x, "y": 20},
        "local": {"x": col1_x, "y": 20},
        "aws": {"x": col1_x, "y": 290},
        "web": {"x": col1_x, "y": 560},
        "health": {"x": col2_x, "y": 20},
        "security": {"x": col2_x, "y": 290},
        "alerts": {"x": col2_x, "y": 560},
    }
    return dict(layout.get(window_key, {"x": col1_x, "y": 20}))


class HudWindow(Gtk.Window):
    def __init__(
        self,
        controller: "HudController",
        window_key: str,
        title: str,
        sections: list[str],
    ):
        super().__init__(type=Gtk.WindowType.TOPLEVEL)
        self.controller = controller
        self.window_key = window_key
        self.sections = sections
        self._drag_active = False
        self._drag_pending = False
        self._drag_start_root = (0.0, 0.0)
        self._drag_start_pos = [24, 24]

        self.set_title(title)
        _apply_window_icon(self)
        self.set_decorated(False)
        self.set_app_paintable(True)
        self.set_resizable(False)
        self.set_skip_taskbar_hint(True)
        self.set_skip_pager_hint(True)

        screen = self.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None and screen.is_composited():
            self.set_visual(visual)

        self.get_style_context().add_class("hud-window")

        if HAS_LAYER_SHELL:
            GtkLayerShell.init_for_window(self)
            GtkLayerShell.set_namespace(self, f"sihiza-hud-{window_key}")
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.TOP, True)
            GtkLayerShell.set_anchor(self, GtkLayerShell.Edge.LEFT, True)
            GtkLayerShell.set_keyboard_mode(self, GtkLayerShell.KeyboardMode.NONE)
        self.apply_layer(bool(self.controller.cfg.ui.get("always_on_top", False)))
        self.connect("configure-event", self._on_configured)

        self.outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.outer.get_style_context().add_class("hud-container")
        self.add(self.outer)

        self.drag_box = Gtk.EventBox()
        self.drag_box.set_visible_window(False)
        self.drag_box.add_events(
            Gdk.EventMask.BUTTON_PRESS_MASK
            | Gdk.EventMask.BUTTON_RELEASE_MASK
            | Gdk.EventMask.POINTER_MOTION_MASK
        )
        self.drag_box.connect("button-press-event", self._on_drag_start)
        self.drag_box.connect("motion-notify-event", self._on_drag_motion)
        self.drag_box.connect("button-release-event", self._on_drag_end)

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        header.get_style_context().add_class("hud-header")

        self.title_lbl = Gtk.Label(label=title)
        self.title_lbl.set_xalign(0.0)
        self.title_lbl.get_style_context().add_class("hud-title")
        header.pack_start(self.title_lbl, True, True, 0)

        self.header_badge = Gtk.Label(label="")
        self.header_badge.set_xalign(1.0)
        self.header_badge.get_style_context().add_class("card-badge")
        if window_key != "unified":
            header.pack_end(self.header_badge, False, False, 4)

        self.drag_box.add(header)

        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        top_bar.pack_start(self.drag_box, True, True, 0)

        if window_key == "unified" or window_key == sections[0]:
            btn_mode = Gtk.Button(label="◫")
            btn_mode.set_relief(Gtk.ReliefStyle.NONE)
            btn_mode.set_tooltip_text(self.controller.t("tray_mode_split"))
            btn_mode.get_style_context().add_class("icon-btn")
            btn_mode.connect("clicked", lambda *_: self.controller.toggle_mode())
            top_bar.pack_end(btn_mode, False, False, 0)

            btn_layer = Gtk.Button(label="◈")
            btn_layer.set_relief(Gtk.ReliefStyle.NONE)
            btn_layer.set_tooltip_text(self.controller.t("layer_top"))
            btn_layer.get_style_context().add_class("icon-btn")
            btn_layer.connect("clicked", lambda *_: self.controller.toggle_layer())
            top_bar.pack_end(btn_layer, False, False, 0)

            btn_cfg = Gtk.Button(label="⚙")
            btn_cfg.set_relief(Gtk.ReliefStyle.NONE)
            btn_cfg.set_tooltip_text(self.controller.t("tray_settings"))
            btn_cfg.get_style_context().add_class("icon-btn")
            btn_cfg.connect("clicked", lambda *_: self.controller.open_settings())
            top_bar.pack_end(btn_cfg, False, False, 0)

        btn_hide = Gtk.Button(label="✕")
        btn_hide.set_relief(Gtk.ReliefStyle.NONE)
        btn_hide.set_tooltip_text(self.controller.t("tray_show_hide"))
        btn_hide.get_style_context().add_class("icon-btn")
        btn_hide.connect("clicked", lambda *_: self.controller.hide_window(self.window_key))
        top_bar.pack_end(btn_hide, False, False, 0)

        self.outer.pack_start(top_bar, False, False, 0)

        self.body_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        if window_key == "unified":
            self.scroller = Gtk.ScrolledWindow()
            self.scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            self.scroller.set_propagate_natural_height(True)
            self.scroller.set_max_content_height(780)
            self.scroller.add(self.body_box)
            self.outer.pack_start(self.scroller, True, True, 0)
        else:
            self.scroller = None
            self.outer.pack_start(self.body_box, True, True, 0)

        self.section_containers: dict[str, Gtk.Box] = {}
        self.section_badges: dict[str, Gtk.Label] = {}
        self._build_section_frames()
        self.apply_geometry()

    def _build_section_frames(self) -> None:
        for child in list(self.body_box.get_children()):
            self.body_box.remove(child)
        self.section_containers.clear()
        self.section_badges.clear()

        for sec in self.sections:
            card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            card.get_style_context().add_class("hud-card")

            if self.window_key == "unified":
                s_head = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
                s_lbl = Gtk.Label(label=self.controller.t(f"sec_{sec}", sec.upper()))
                s_lbl.set_xalign(0.0)
                s_lbl.get_style_context().add_class("card-title")

                badge = Gtk.Label(label="")
                badge.set_xalign(1.0)
                badge.get_style_context().add_class("card-badge")

                s_head.pack_start(s_lbl, True, True, 0)
                s_head.pack_end(badge, False, False, 0)
                card.pack_start(s_head, False, False, 0)
            else:
                badge = self.header_badge

            content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=3)
            card.pack_start(content, False, False, 0)

            self.body_box.pack_start(card, False, False, 0)
            self.section_containers[sec] = content
            self.section_badges[sec] = badge

    def apply_layer(self, always_on_top: bool) -> None:
        if HAS_LAYER_SHELL:
            target = (
                GtkLayerShell.Layer.TOP
                if always_on_top
                else GtkLayerShell.Layer.BOTTOM
            )
            GtkLayerShell.set_layer(self, target)
        else:
            self.set_keep_above(always_on_top)

    def apply_geometry(self) -> None:
        ui = self.controller.cfg.ui
        width = int(ui.get("width", 355))
        if self.window_key == "unified":
            self.set_size_request(width, -1)
        else:
            self.set_size_request(max(290, width - 20), -1)

        pos = ui.get("positions", {}).get(self.window_key) or _default_pos_for(
            self.window_key, width
        )
        self.move_to(int(pos.get("x", 24)), int(pos.get("y", 24)))

    def move_to(self, x: int, y: int) -> None:
        x = max(0, x)
        y = max(0, y)
        if HAS_LAYER_SHELL:
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.LEFT, x)
            GtkLayerShell.set_margin(self, GtkLayerShell.Edge.TOP, y)
        else:
            self.move(x, y)

    def _on_configured(self, *_args) -> bool:
        self._drag_pending = False
        return False

    def _on_drag_start(self, _w, event: Gdk.EventButton) -> bool:
        if event.button != 1:
            return False
        self._drag_active = True
        self._drag_pending = False
        self._drag_start_root = (event.x, event.y)
        width = int(self.controller.cfg.ui.get("width", 355))
        pos = self.controller.cfg.ui.get("positions", {}).get(
            self.window_key
        ) or _default_pos_for(self.window_key, width)
        self._drag_start_pos = [int(pos.get("x", 24)), int(pos.get("y", 24))]
        return True

    def _on_drag_motion(self, _w, event: Gdk.EventMotion) -> bool:
        if not self._drag_active or self._drag_pending:
            return False
        dx = max(-24, min(24, int(round(event.x - self._drag_start_root[0]))))
        dy = max(-24, min(24, int(round(event.y - self._drag_start_root[1]))))
        if dx == 0 and dy == 0:
            return True

        nx = max(0, self._drag_start_pos[0] + dx)
        ny = max(0, self._drag_start_pos[1] + dy)
        if nx == self._drag_start_pos[0] and ny == self._drag_start_pos[1]:
            return True
        self._drag_start_pos[0] = nx
        self._drag_start_pos[1] = ny
        self._drag_pending = True
        self.move_to(nx, ny)
        GLib.timeout_add(45, lambda: setattr(self, "_drag_pending", False) or False)
        self.controller.cfg.ui.setdefault("positions", {})[self.window_key] = {
            "x": nx,
            "y": ny,
        }
        return True

    def _on_drag_end(self, _w, _event: Gdk.EventButton) -> bool:
        if self._drag_active:
            self._drag_active = False
            self._drag_pending = False
            self.controller.cfg.save_ui()
        return True


class SettingsDialog(Gtk.Dialog):
    def __init__(self, controller: "HudController"):
        super().__init__(
            title=controller.t("settings_title"),
            flags=Gtk.DialogFlags.DESTROY_WITH_PARENT,
        )
        self.controller = controller
        _apply_window_icon(self)
        self.set_default_size(680, 620)
        self.add_button(controller.t("btn_close"), Gtk.ResponseType.CLOSE)
        self.connect("response", lambda *_: self.destroy())
        self.connect("destroy", self._on_closed)

        notebook = Gtk.Notebook()
        self.get_content_area().pack_start(notebook, True, True, 6)

        notebook.append_page(self._build_general_tab(), Gtk.Label(label=controller.t("tab_general")))
        notebook.append_page(self._build_appearance_tab(), Gtk.Label(label=controller.t("tab_style")))
        notebook.append_page(self._build_targets_tab(), Gtk.Label(label=controller.t("tab_targets")))
        notebook.append_page(self._build_templates_tab(), Gtk.Label(label="Templates"))
        notebook.append_page(self._build_alerts_tab(), Gtk.Label(label=controller.t("tab_alerts")))
        notebook.append_page(self._build_help_tab(), Gtk.Label(label=controller.t("tab_about")))
        self.show_all()

    def _on_closed(self, *_args) -> None:
        import gc

        self.controller._settings_dlg = None
        GLib.idle_add(lambda: (gc.collect(), False)[-1])

    def _build_general_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        ui = self.controller.cfg.ui
        t = self.controller.t

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        row = 0

        grid.attach(Gtk.Label(label=t("mode_label"), xalign=0), 0, row, 1, 1)
        mode_combo = Gtk.ComboBoxText()
        mode_combo.append("unified", t("mode_unified"))
        mode_combo.append("split", t("mode_split"))
        mode_combo.set_active_id(ui.get("mode", "unified"))
        mode_combo.connect("changed", self._on_mode_changed)
        grid.attach(mode_combo, 1, row, 1, 1)
        row += 1

        top_chk = Gtk.CheckButton(label="Mantener siempre encima")
        top_chk.set_active(bool(ui.get("always_on_top", False)))
        top_chk.connect("toggled", self._on_layer_toggled)
        grid.attach(top_chk, 0, row, 2, 1)
        row += 1

        grid.attach(Gtk.Label(label=t("lang_label"), xalign=0), 0, row, 1, 1)
        lang_combo = Gtk.ComboBoxText()
        for code, name in self.controller.translator.available_languages():
            lang_combo.append(code, name)
        lang_combo.set_active_id(ui.get("lang", "es"))
        lang_combo.connect("changed", self._on_lang_changed)
        grid.attach(lang_combo, 1, row, 1, 1)
        row += 1

        box.pack_start(grid, False, False, 0)

        perf_frame = Gtk.Frame(label="⚡ Rendimiento y Potencia")
        pgrid = Gtk.Grid(column_spacing=12, row_spacing=8)
        pgrid.set_border_width(10)

        pgrid.attach(Gtk.Label(label="Perfil de potencia:", xalign=0), 0, 0, 1, 1)
        prof_cb = Gtk.ComboBoxText()
        prof_cb.append("eco", "🌱 Eco / Bajo consumo (batería)")
        prof_cb.append("balanced", "⚖ Balanceado (recomendado)")
        prof_cb.append("turbo", "🚀 Turbo / Tiempo real")
        prof_cb.append("custom", "🎛 Personalizado")
        prof_cb.set_active_id(ui.get("perf_profile", "balanced"))
        if prof_cb.get_active() < 0:
            prof_cb.set_active(1)
        pgrid.attach(prof_cb, 1, 0, 1, 1)

        sp_loc = Gtk.SpinButton.new_with_range(1, 60, 1)
        sp_loc.set_value(int(ui.get("local_interval_sec", 3)))
        pgrid.attach(Gtk.Label(label=t("interval_local"), xalign=0), 0, 1, 1, 1)
        pgrid.attach(sp_loc, 1, 1, 1, 1)

        sp_cld = Gtk.SpinButton.new_with_range(5, 300, 5)
        sp_cld.set_value(int(ui.get("cloud_interval_sec", 30)))
        pgrid.attach(Gtk.Label(label="Intervalo Cloud / Web / ISP (seg):", xalign=0), 0, 2, 1, 1)
        pgrid.attach(sp_cld, 1, 2, 1, 1)

        sp_aws = Gtk.SpinButton.new_with_range(30, 600, 15)
        sp_aws.set_value(int(ui.get("aws_interval_sec", 120)))
        pgrid.attach(Gtk.Label(label="Intervalo AWS / SSH (seg):", xalign=0), 0, 3, 1, 1)
        pgrid.attach(sp_aws, 1, 3, 1, 1)

        sp_ss = Gtk.SpinButton.new_with_range(1, 10, 1)
        sp_ss.set_value(int(ui.get("ss_every_n_ticks", 2)))
        pgrid.attach(Gtk.Label(label="Puertos/conexiones (ss) cada N ciclos:", xalign=0), 0, 4, 1, 1)
        pgrid.attach(sp_ss, 1, 4, 1, 1)

        chk_pause_ss = Gtk.CheckButton(label="Pausar sondeo de puertos (ss) cuando el HUD está oculto")
        chk_pause_ss.set_active(bool(ui.get("pause_ss_when_hidden", True)))
        pgrid.attach(chk_pause_ss, 0, 5, 2, 1)

        syncing_perf = {"busy": False}

        def _apply_custom_perf(*_a):
            if syncing_perf["busy"]:
                return
            syncing_perf["busy"] = True
            ui["local_interval_sec"] = int(sp_loc.get_value())
            ui["cloud_interval_sec"] = int(sp_cld.get_value())
            ui["aws_interval_sec"] = int(sp_aws.get_value())
            ui["ss_every_n_ticks"] = int(sp_ss.get_value())
            ui["pause_ss_when_hidden"] = chk_pause_ss.get_active()
            ui["perf_profile"] = "custom"
            prof_cb.set_active_id("custom")
            self.controller.cfg.save_ui()
            self.controller.reschedule_timers()
            syncing_perf["busy"] = False

        def _on_prof_changed(_cb):
            if syncing_perf["busy"]:
                return
            pid = prof_cb.get_active_id()
            if pid not in PERF_PRESETS:
                return
            syncing_perf["busy"] = True
            pr = PERF_PRESETS[pid]
            ui.update(pr)
            ui["perf_profile"] = pid
            sp_loc.set_value(pr["local_interval_sec"])
            sp_cld.set_value(pr["cloud_interval_sec"])
            sp_aws.set_value(pr["aws_interval_sec"])
            sp_ss.set_value(pr["ss_every_n_ticks"])
            chk_pause_ss.set_active(pr["pause_ss_when_hidden"])
            self.controller.cfg.save_ui()
            self.controller.reschedule_timers()
            syncing_perf["busy"] = False

        prof_cb.connect("changed", _on_prof_changed)
        for sp in (sp_loc, sp_cld, sp_aws, sp_ss):
            sp.connect("value-changed", _apply_custom_perf)
        chk_pause_ss.connect("toggled", _apply_custom_perf)

        perf_frame.add(pgrid)
        box.pack_start(perf_frame, False, False, 0)

        sec_frame = Gtk.Frame(label=t("visible_cards"))
        sec_box = Gtk.FlowBox()
        sec_box.set_max_children_per_line(3)
        sec_box.set_selection_mode(Gtk.SelectionMode.NONE)
        sec_box.set_border_width(8)
        enabled = set(ui.get("enabled_sections", SECTIONS_ORDER))
        for sec in SECTIONS_ORDER:
            chk = Gtk.CheckButton(label=t(f"sec_{sec}", sec))
            chk.set_active(sec in enabled)
            chk.connect("toggled", self._on_section_toggled, sec)
            sec_box.add(chk)
        sec_frame.add(sec_box)
        box.pack_start(sec_frame, False, False, 0)

        reset_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        btn_reset = Gtk.Button(label="↺ Restablecer configuración por defecto")

        def on_reset(_b):
            dlg = Gtk.Dialog(title="Restablecer configuración", transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_button("Cancelar", Gtk.ResponseType.CANCEL)
            dlg.add_button("Restablecer", Gtk.ResponseType.OK)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            vb.set_border_width(12)
            vb.pack_start(Gtk.Label(label="Se restablecerán apariencia, idioma, ventanas y alertas por defecto.", xalign=0), False, False, 0)
            chk_all = Gtk.CheckButton(label="También restablecer Hosts, Sitios Web y Servicios (targets.json)")
            vb.pack_start(chk_all, False, False, 0)
            dlg.get_content_area().pack_start(vb, True, True, 0)
            dlg.show_all()
            if dlg.run() == Gtk.ResponseType.OK:
                self.controller.cfg.reset_defaults(keep_targets=not chk_all.get_active())
                self.controller.translator.set_lang(self.controller.cfg.ui.get("lang", "es"))
                self.controller.alert_engine.update_cfg(self.controller.cfg.alerts)
                self.controller.apply_css()
                self.controller.rebuild_windows()
                self.destroy()
            dlg.destroy()

        btn_reset.connect("clicked", on_reset)
        reset_box.pack_end(btn_reset, False, False, 0)
        box.pack_end(reset_box, False, False, 4)
        return box

    def _build_templates_tab(self) -> Gtk.Widget:
        sc_outer = Gtk.ScrolledWindow()
        sc_outer.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        box.set_border_width(10)
        sc_outer.add(box)
        tpl_dir = os.path.join(self.controller.cfg.cfg_dir, "templates")
        os.makedirs(tpl_dir, exist_ok=True)

        box.pack_start(
            Gtk.Label(label=f"Templates instalados (XML / JSON / YAML): {tpl_dir}", xalign=0),
            False,
            False,
            0,
        )

        store = Gtk.ListStore(str, str, str)
        tree = Gtk.TreeView(model=store)
        for ci, ct in enumerate(["Archivo", "Tamaño"]):
            rend = Gtk.CellRendererText()
            if ci == 0:
                rend.set_property("ellipsize", Pango.EllipsizeMode.MIDDLE)
            col = Gtk.TreeViewColumn(ct, rend, text=ci + 1)
            col.set_resizable(True)
            col.set_expand(ci == 0)
            if ci == 1:
                col.set_min_width(75)
            tree.append_column(col)

        def reload_tpls():
            store.clear()
            for fn in sorted(os.listdir(tpl_dir)):
                if fn.lower().endswith((".xml", ".json", ".yaml", ".yml")):
                    sz = os.path.getsize(os.path.join(tpl_dir, fn))
                    store.append([os.path.join(tpl_dir, fn), fn, f"{max(1, sz // 1024)} KB"])

        reload_tpls()
        sw = Gtk.ScrolledWindow()
        sw.set_min_content_height(100)
        sw.add(tree)
        box.pack_start(sw, False, False, 0)

        status_lbl = Gtk.Label(label="", xalign=0)
        status_lbl.set_ellipsize(Pango.EllipsizeMode.END)

        bar1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_load = Gtk.Button(label="📂 Cargar archivo...")
        btn_rm = Gtk.Button(label="Quitar")
        bar1.pack_start(btn_load, False, False, 0)
        bar1.pack_start(btn_rm, False, False, 0)
        box.pack_start(bar1, False, False, 0)

        # Built-in 15 templates
        bi_frame = Gtk.Frame(label=f"Catálogo integrado ({len(_zbx().BUILTIN_TEMPLATES)})")
        bi_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        bi_row.set_border_width(6)
        preset_cb = Gtk.ComboBoxText()
        for tpl in _zbx().BUILTIN_TEMPLATES:
            preset_cb.append(tpl["id"], tpl["name"])
        preset_cb.set_active(0)
        btn_install_bi = Gtk.Button(label="⬇ Instalar")
        bi_row.pack_start(preset_cb, True, True, 0)
        bi_row.pack_end(btn_install_bi, False, False, 0)
        bi_frame.add(bi_row)
        box.pack_start(bi_frame, False, False, 0)

        # GitHub Zabbix Live Browser
        gh_frame = Gtk.Frame(label="🔍 Buscar en GitHub Zabbix (Oficial / Comunidad)")
        gh_vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        gh_vb.set_border_width(6)

        gh_top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        repo_cb = Gtk.ComboBoxText()
        repo_cb.append("zabbix/zabbix", "Oficial (zabbix/zabbix)")
        repo_cb.append("zabbix/community-templates", "Comunidad (community-templates)")
        repo_cb.set_active_id("zabbix/zabbix")
        gh_search = Gtk.Entry()
        gh_search.set_placeholder_text("Filtrar: linux, docker, postgres, aws, nginx...")
        btn_gh_fetch = Gtk.Button(label="🔄 Buscar")
        gh_top.pack_start(repo_cb, False, False, 0)
        gh_top.pack_start(gh_search, True, True, 0)
        gh_top.pack_end(btn_gh_fetch, False, False, 0)
        gh_vb.pack_start(gh_top, False, False, 0)

        gh_store = Gtk.ListStore(str, str, str)
        gh_tree = Gtk.TreeView(model=gh_store)
        for ci, ct in enumerate(["Categoría", "Plantilla"]):
            rend = Gtk.CellRendererText()
            if ci == 1:
                rend.set_property("ellipsize", Pango.EllipsizeMode.END)
            col = Gtk.TreeViewColumn(ct, rend, text=ci + 1)
            col.set_resizable(True)
            if ci == 0:
                col.set_expand(False)
                col.set_min_width(85)
                col.set_max_width(130)
            else:
                col.set_expand(True)
            gh_tree.append_column(col)

        gh_sw = Gtk.ScrolledWindow()
        gh_sw.set_min_content_height(110)
        gh_sw.add(gh_tree)
        gh_vb.pack_start(gh_sw, True, True, 0)

        gh_items_cache: list[dict] = []

        def filter_gh(*_a):
            q = gh_search.get_text().strip().lower()
            gh_store.clear()
            cnt = 0
            for item in gh_items_cache:
                if q and q not in item["path"].lower() and q not in item["name"].lower():
                    continue
                gh_store.append([item["raw_url"], item["category"], item["name"]])
                cnt += 1
                if cnt >= 60:
                    break

        gh_search.connect("changed", filter_gh)
        gh_frame.add(gh_vb)
        box.pack_start(gh_frame, True, True, 0)

        # Download external URL
        dl_frame = Gtk.Frame(label="URL directa (.yaml / .xml / .json)")
        dl_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        dl_row.set_border_width(6)
        url_ent = Gtk.Entry()
        url_ent.set_placeholder_text("https://raw.githubusercontent.com/zabbix/zabbix/master/templates/...")
        btn_dl = Gtk.Button(label="⬇ Descargar")
        dl_row.pack_start(url_ent, True, True, 0)
        dl_row.pack_end(btn_dl, False, False, 0)
        dl_frame.add(dl_row)
        box.pack_start(dl_frame, False, False, 0)
        box.pack_start(status_lbl, False, False, 0)

        def on_gh_select(_sel):
            m, it = gh_tree.get_selection().get_selected()
            if it:
                url_ent.set_text(m.get_value(it, 0))

        gh_tree.get_selection().connect("changed", on_gh_select)

        def on_gh_fetch(_b):
            repo = repo_cb.get_active_id() or "zabbix/zabbix"
            branch = "master" if repo == "zabbix/zabbix" else "main"
            status_lbl.set_text(f"Consultando {repo}...")

            def worker():
                try:
                    items = _zbx().fetch_github_zabbix_templates(repo, branch)
                    gh_items_cache[:] = items
                    GLib.idle_add(lambda: (filter_gh(), status_lbl.set_text(f"Encontradas {len(items)} plantillas en {repo}"), False)[-1])
                except Exception as exc:
                    GLib.idle_add(status_lbl.set_text, f"Error GitHub: {str(exc)[:60]}")

            threading.Thread(target=worker, daemon=True).start()

        def on_install_bi(_b):
            tid = preset_cb.get_active_id()
            if not tid:
                return
            dst = _zbx().install_builtin_template(tid, self.controller.cfg.cfg_dir)
            reload_tpls()
            status_lbl.set_text(f"Guardado en biblioteca: {os.path.basename(dst)} (asígnalo en Administración → Editar Host)")

        def on_load(_b):
            import shutil
            dlg = Gtk.FileChooserDialog(title="Seleccionar template XML, JSON o YAML", parent=self, action=Gtk.FileChooserAction.OPEN)
            dlg.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Cargar", Gtk.ResponseType.OK)
            flt = Gtk.FileFilter()
            flt.set_name("XML / JSON / YAML")
            for pat in ("*.xml", "*.json", "*.yaml", "*.yml"):
                flt.add_pattern(pat)
            dlg.add_filter(flt)
            if dlg.run() == Gtk.ResponseType.OK:
                src = dlg.get_filename()
                dst = os.path.join(tpl_dir, os.path.basename(src))
                shutil.copy2(src, dst)
                reload_tpls()
                status_lbl.set_text(f"Guardado: {os.path.basename(src)} (asígnalo en Editar Host)")
            dlg.destroy()

        def on_rm(_b):
            sel = tree.get_selection()
            m, it = sel.get_selected()
            if it:
                p = m.get_value(it, 0)
                if os.path.isfile(p):
                    os.remove(p)
                reload_tpls()

        def on_dl(_b):
            u = url_ent.get_text().strip()
            if not u:
                return
            status_lbl.set_text("Descargando...")

            def worker():
                try:
                    dst = _zbx().download_template_to_dir(u, self.controller.cfg.cfg_dir)
                    GLib.idle_add(lambda: (reload_tpls(), status_lbl.set_text(f"Descargado: {os.path.basename(dst)} (asígnalo en Editar Host)"), False)[-1])
                except Exception as exc:
                    GLib.idle_add(status_lbl.set_text, f"Error: {str(exc)[:60]}")

            threading.Thread(target=worker, daemon=True).start()

        def on_preview(_m=None):
            sel = tree.get_selection()
            m, it = sel.get_selected()
            if not it:
                return
            p = m.get_value(it, 0)
            try:
                txt = open(p, encoding="utf-8", errors="replace").read(16000)
            except Exception as exc:
                txt = str(exc)
            dlg = Gtk.Dialog(title=os.path.basename(p), transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_button("Cerrar", Gtk.ResponseType.CLOSE)
            dlg.set_default_size(600, 420)
            tv = Gtk.TextView(editable=False, monospace=True)
            tv.get_buffer().set_text(txt)
            ps = Gtk.ScrolledWindow()
            ps.add(tv)
            dlg.get_content_area().pack_start(ps, True, True, 0)
            dlg.show_all()
            dlg.run()
            dlg.destroy()

        def on_local_ctx(tv, event):
            if event.button != 3:
                return False
            path_info = tv.get_path_at_pos(int(event.x), int(event.y))
            if path_info:
                tv.get_selection().select_path(path_info[0])
            menu = Gtk.Menu()
            for lbl, cb in [
                ("👁 Ver contenido", on_preview),
                ("🗑 Borrar", on_rm),
            ]:
                mi = Gtk.MenuItem(label=lbl)
                mi.connect("activate", cb)
                menu.append(mi)
            menu.show_all()
            menu.popup_at_pointer(event)
            return True

        def on_gh_ctx(tv, event):
            if event.button != 3:
                return False
            path_info = tv.get_path_at_pos(int(event.x), int(event.y))
            if path_info:
                tv.get_selection().select_path(path_info[0])
                m, it = tv.get_selection().get_selected()
                if it:
                    url_ent.set_text(m.get_value(it, 0))
            menu = Gtk.Menu()
            mi_dl = Gtk.MenuItem(label="⬇ Descargar plantilla")
            mi_dl.connect("activate", on_dl)
            mi_cp = Gtk.MenuItem(label="🔗 Copiar URL")
            mi_cp.connect(
                "activate",
                lambda *_: Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).set_text(url_ent.get_text(), -1),
            )
            menu.append(mi_dl)
            menu.append(mi_cp)
            menu.show_all()
            menu.popup_at_pointer(event)
            return True

        tree.connect("button-press-event", on_local_ctx)
        tree.connect("row-activated", lambda *_a: on_preview())
        gh_tree.connect("button-press-event", on_gh_ctx)
        gh_tree.connect("row-activated", lambda *_a: on_dl(None))

        btn_load.connect("clicked", on_load)
        btn_rm.connect("clicked", on_rm)
        btn_install_bi.connect("clicked", on_install_bi)
        btn_gh_fetch.connect("clicked", on_gh_fetch)
        btn_dl.connect("clicked", on_dl)
        return sc_outer

    def _build_appearance_tab(self) -> Gtk.Widget:
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        sc.add(box)
        ui = self.controller.cfg.ui
        t = self.controller.t

        # 1. Full Theme Presets
        theme_frame = Gtk.Frame(label="Temas completos")
        theme_flow = Gtk.FlowBox()
        theme_flow.set_max_children_per_line(3)
        theme_flow.set_selection_mode(Gtk.SelectionMode.NONE)
        theme_flow.set_border_width(8)
        themes = [
            ("Midnight Cyan", "#58a6ff", "#0d1117", "#161b22", 0.94),
            ("Emerald Matrix", "#3fb950", "#09110d", "#111c16", 0.94),
            ("Nord Frost", "#88c0d0", "#2e3440", "#3b4252", 0.94),
            ("Amber Pro", "#e3b341", "#14110b", "#1e1911", 0.95),
            ("Violet Glass", "#a371f7", "#120e1c", "#1b1629", 0.90),
            ("High Contrast", "#00e5ff", "#000000", "#121212", 0.98),
        ]

        # Live preview card
        prev_frame = Gtk.Frame(label="Vista previa en vivo")
        prev_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        prev_box.set_border_width(8)
        prev_card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        prev_card.get_style_context().add_class("hud-card")
        prev_title = Gtk.Label(label="⚡ SIHIZA HUD · PC LOCAL", xalign=0)
        prev_title.get_style_context().add_class("hud-title")
        prev_card.pack_start(prev_title, False, False, 0)
        prev_card.pack_start(KVRow("CPU", "24.5% (43°C)"), False, False, 0)
        prev_card.pack_start(KVRow("example.com", "SSL 78d · 310ms", "#3fb950"), False, False, 0)
        prev_box.pack_start(prev_card, False, False, 0)
        prev_frame.add(prev_box)

        def apply_theme(acc, bgc, cardc, op):
            ui["accent"] = acc
            ui["bg_color"] = bgc
            ui["card_color"] = cardc
            ui["opacity"] = op
            self.controller.cfg.save_ui()
            self.controller.apply_css()

        for tname, acc, bgc, cardc, op in themes:
            b = Gtk.Button(label=tname)
            b.connect("clicked", lambda _b, a=acc, bg=bgc, cc=cardc, o=op: apply_theme(a, bg, cc, o))
            theme_flow.add(b)
        theme_frame.add(theme_flow)
        box.pack_start(theme_frame, False, False, 0)

        # 2. Custom Colors & Typography / Geometry
        grid = Gtk.Grid(column_spacing=12, row_spacing=8)

        def make_color_btn(key: str, default_hex: str):
            rg = Gdk.RGBA()
            rg.parse(ui.get(key, default_hex))
            cb = Gtk.ColorButton.new_with_rgba(rg)

            def on_c(btn):
                r = btn.get_rgba()
                hx = "#{:02x}{:02x}{:02x}".format(int(r.red * 255), int(r.green * 255), int(r.blue * 255))
                self._update_ui_key(key, hx)
                self.controller.apply_css()

            cb.connect("color-set", on_c)
            return cb

        grid.attach(Gtk.Label(label=t("accent_color"), xalign=0), 0, 0, 1, 1)
        grid.attach(make_color_btn("accent", "#58a6ff"), 1, 0, 1, 1)

        grid.attach(Gtk.Label(label="Color de fondo", xalign=0), 0, 1, 1, 1)
        grid.attach(make_color_btn("bg_color", "#0d1117"), 1, 1, 1, 1)

        grid.attach(Gtk.Label(label="Color de tarjetas", xalign=0), 0, 2, 1, 1)
        grid.attach(make_color_btn("card_color", "#161b22"), 1, 2, 1, 1)

        grid.attach(Gtk.Label(label=t("opacity_label"), xalign=0), 0, 3, 1, 1)
        op_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0.25, 1.0, 0.05)
        op_scale.set_value(float(ui.get("opacity", 0.94)))
        op_scale.set_hexpand(True)
        op_scale.connect("value-changed", lambda s: (self._update_ui_key("opacity", round(float(s.get_value()), 2)), self.controller.apply_css()))
        grid.attach(op_scale, 1, 3, 1, 1)

        grid.attach(Gtk.Label(label="Ancho (px)", xalign=0), 0, 4, 1, 1)
        w_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 280, 560, 10)
        w_scale.set_value(int(ui.get("width", 355)))
        w_scale.connect("value-changed", lambda s: (self._update_ui_key("width", int(s.get_value())), self.controller.reapply_geometries()))
        grid.attach(w_scale, 1, 4, 1, 1)

        grid.attach(Gtk.Label(label="Tamaño de fuente (px)", xalign=0), 0, 5, 1, 1)
        f_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 9, 15, 1)
        f_scale.set_value(int(ui.get("font_size", 11)))
        f_scale.connect("value-changed", lambda s: (self._update_ui_key("font_size", int(s.get_value())), self.controller.apply_css()))
        grid.attach(f_scale, 1, 5, 1, 1)

        grid.attach(Gtk.Label(label="Radio de bordes (px)", xalign=0), 0, 6, 1, 1)
        r_scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 18, 1)
        r_scale.set_value(int(ui.get("border_radius", 12)))
        r_scale.connect("value-changed", lambda s: (self._update_ui_key("border_radius", int(s.get_value())), self.controller.apply_css()))
        grid.attach(r_scale, 1, 6, 1, 1)

        cmp_chk = Gtk.CheckButton(label="Modo compacto (menos espacio entre filas)")
        cmp_chk.set_active(bool(ui.get("compact", False)))
        cmp_chk.connect("toggled", lambda c: (self._update_ui_key("compact", c.get_active()), self.controller.apply_css()))
        grid.attach(cmp_chk, 0, 7, 2, 1)

        box.pack_start(grid, False, False, 0)
        box.pack_start(prev_frame, False, False, 0)
        return sc

    def _build_targets_tab(self) -> Gtk.Widget:
        outer = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        outer.set_border_width(10)
        t = self.controller.t
        targets = self.controller.cfg.targets
        categories = targets.setdefault("categories", {})

        # Top toolbar: Category filter + Host / Category / XML-JSON buttons
        top_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        top_bar.pack_start(Gtk.Label(label="Categoría:", xalign=0), False, False, 0)
        cat_combo = Gtk.ComboBoxText()

        def rebuild_cat_combo(select_id: str = "all"):
            cat_combo.remove_all()
            cat_combo.append("all", "Todos los Hosts")
            for cid, cinfo in categories.items():
                cat_combo.append(cid, f"{cinfo.get('icon', '•')} {cinfo.get('name', cid)}")
            cat_combo.set_active_id(select_id if (select_id == "all" or select_id in categories) else "all")

        rebuild_cat_combo()
        top_bar.pack_start(cat_combo, True, True, 0)

        btn_add_host = Gtk.Button(label="+ Host")
        btn_cats = Gtk.Button(label="⚙ Categorías")
        btn_import = Gtk.Button(label="📥 Importar")
        btn_export = Gtk.Button(label="📤 Exportar")
        top_bar.pack_end(btn_export, False, False, 0)
        top_bar.pack_end(btn_import, False, False, 0)
        top_bar.pack_end(btn_cats, False, False, 0)
        top_bar.pack_end(btn_add_host, False, False, 0)
        outer.pack_start(top_bar, False, False, 0)

        # Hosts Table: [row_id, icon_name, Host, Categoría/Template, Destino, Estado/Ítems, Alerta]
        store = Gtk.ListStore(str, str, str, str, str, str, str)
        tree = Gtk.TreeView(model=store)
        tree.set_headers_visible(True)
        tree.set_grid_lines(Gtk.TreeViewGridLines.HORIZONTAL)

        col0 = Gtk.TreeViewColumn("Host")
        pb_rend = Gtk.CellRendererPixbuf()
        txt_rend = Gtk.CellRendererText()
        col0.pack_start(pb_rend, False)
        col0.pack_start(txt_rend, True)
        col0.add_attribute(pb_rend, "icon-name", 1)
        col0.add_attribute(txt_rend, "text", 2)
        col0.set_resizable(True)
        col0.set_expand(True)
        tree.append_column(col0)

        for idx, title in enumerate(["Categoría / Template", "Destino", "Ítems / Estado", "Alerta"]):
            renderer = Gtk.CellRendererText()
            col = Gtk.TreeViewColumn(title, renderer, text=idx + 3)
            col.set_resizable(True)
            col.set_expand(idx in (1, 2))
            tree.append_column(col)

        sw = Gtk.ScrolledWindow()
        sw.set_policy(Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.AUTOMATIC)
        sw.set_min_content_height(190)
        sw.add(tree)
        outer.pack_start(sw, True, True, 0)

        # Action bar
        act_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_edit_host = Gtk.Button(label="✎ Editar Host (Ítems y Triggers)")
        btn_test_sel = Gtk.Button(label=f"▶ {t('btn_test')}")
        btn_del_sel = Gtk.Button(label=t("btn_remove"))
        status_lbl = Gtk.Label(label="", xalign=1)
        act_bar.pack_start(btn_edit_host, False, False, 0)
        act_bar.pack_start(btn_test_sel, False, False, 0)
        act_bar.pack_start(btn_del_sel, False, False, 0)
        act_bar.pack_end(status_lbl, True, True, 0)
        outer.pack_start(act_bar, False, False, 0)

        # Live Host Items Inspector
        detail_frame = Gtk.Frame(label="Ítems monitoreados del Host (en vivo)")
        detail_sw = Gtk.ScrolledWindow()
        detail_sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        detail_sw.set_min_content_height(130)
        detail_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        detail_box.set_border_width(6)
        detail_sw.add(detail_box)
        detail_frame.add(detail_sw)
        outer.pack_start(detail_frame, False, False, 0)

        def _live_maps():
            cloud_d = self.controller._cloud_data or {}
            local_d = self.controller._last_local_data or {}
            web_map = {w[1]: w for w in cloud_d.get("web_items", [])}
            hl_map = {h[1]: h for h in cloud_d.get("health_items", [])}
            srv_map = {s.get("name", ""): s for s in cloud_d.get("servers", [])}
            disk_map = {d[0]: d for d in local_d.get("disks", [])}
            return local_d, cloud_d, web_map, hl_map, srv_map, disk_map

        def _cat_label(cid: str) -> str:
            c = categories.get(cid, {})
            return f"{c.get('icon', '•')} {c.get('name', cid)}"

        def refresh_table(*_args):
            cat = cat_combo.get_active_id() or "all"
            store.clear()
            local_d, cloud_d, web_map, hl_map, srv_map, _disk_map = _live_maps()

            if cat in ("all", "local_workstation"):
                lh = targets.get("local_host", {})
                n_disks = len(targets.get("local_disks", []))
                loc_stat = f"CPU {local_d.get('cpu_pct', 0):.0f}% · RAM {local_d.get('mem_pct', 0):.0f}% · {n_disks} discos" if local_d else f"{n_disks} discos"
                store.append(["host_local", lh.get("icon_name", "computer"), lh.get("name", "PC Local"), _cat_label(lh.get("category", "local_workstation")), local_d.get("ip_str", "localhost"), loc_stat, "ON"])

            if cat in ("all", "remote_server"):
                aws_cfg = targets.get("aws", {})
                if aws_cfg.get("enabled"):
                    aws_d = cloud_d.get("aws") or {}
                    inst = aws_d.get("inst", ("?", "?"))
                    n_c = len((aws_d.get("vps") or {}).get("containers", []))
                    aws_stat = f"ONLINE ({inst[1]}) · {n_c} cont." if aws_d.get("auth_ok") else "OFF / Auth"
                    store.append(["aws_primary", aws_cfg.get("icon_name", "weather-few-clouds"), aws_cfg.get("name") or aws_cfg.get("instance_name", "AWS"), _cat_label(aws_cfg.get("category", "remote_server")), aws_cfg.get("region", ""), aws_stat, "ON"])

                for idx, srv in enumerate(targets.get("servers", [])):
                    c_id = srv.get("category", "remote_server")
                    sl = srv_map.get(srv.get("name", ""))
                    det = ("ONLINE" if sl.get("ok") else "OFF") if sl else srv.get("provider", "ssh")
                    al = "ON" if srv.get("alert_enabled", True) else "OFF"
                    store.append([f"srv:{idx}", srv.get("icon_name", "network-server"), srv.get("name", ""), _cat_label(c_id), srv.get("host", srv.get("instance_name", "")), det, al])

            if cat in ("all", "web_api"):
                for idx, s in enumerate(targets.get("cloud", [])):
                    c_id = s.get("category", "web_api")
                    host = s.get("ssl_host") or s.get("base_url", "").replace("https://", "").replace("http://", "").split("/")[0]
                    w_live = web_map.get(host)
                    ep_cnt = len(s.get("endpoints", []))
                    det = f"{w_live[2]} · {ep_cnt} ítems" if w_live else f"{ep_cnt} ítems"
                    al = "ON" if s.get("alert_enabled", True) else "OFF"
                    store.append([f"web:{idx}", s.get("icon_name", "web-browser"), s.get("name", ""), _cat_label(c_id), s.get("base_url", ""), det, al])

            if cat in ("all", "connectivity"):
                ccfg = targets.get("connectivity", {})
                cd = cloud_d.get("connectivity") or {}
                if cd.get("enabled"):
                    lk = cd.get("link") or {}
                    ltype = lk.get("type")
                    if not cd.get("link_ok", True):
                        c_stat = "Sin enlace (cable/Wi-Fi)"
                    elif not cd.get("gateway_ok", True):
                        c_stat = "Sin Router"
                    elif not cd.get("internet_ok", True):
                        c_stat = "Sin Internet"
                    elif not cd.get("system_dns_ok", True) and cd.get("backup_ok", False):
                        c_stat = "DNS equipo caído"
                    elif not cd.get("dns_ok", True):
                        c_stat = "Fallo DNS"
                    else:
                        c_stat = f"Online · {cd.get('isp_ms', '?')}ms · DNS OK"
                    if ltype == "ethernet":
                        sp = f" {lk['speed_mbps']}M" if lk.get("speed_mbps") else ""
                        c_stat += f" · Cableado{sp}"
                    elif cd.get("wifi"):
                        wf = cd["wifi"]
                        c_stat += f" · Wi-Fi {wf['dbm']:.0f}dBm"
                else:
                    c_stat = "Desactivado" if not ccfg.get("enabled", True) else "Consultando..."
                sys_dns = ", ".join((cd.get("system_dns") or []) if cd else [])
                probes_str = (f"Sys: {sys_dns} | " if sys_dns else "") + ", ".join(ccfg.get("dns_probes", ["1.1.1.1", "8.8.8.8"]))
                store.append(["host_conn", ccfg.get("icon_name", "network-server"), ccfg.get("name", "Internet / ISP & Wi-Fi"), _cat_label(ccfg.get("category", "connectivity")), probes_str, c_stat, "ON" if ccfg.get("alert_enabled", True) else "OFF"])

            if cat in ("all", "local_service"):
                for idx, svc in enumerate(targets.get("local_services", [])):
                    c_id = svc.get("category", "local_service")
                    key_lbl = f"{svc.get('name')} :{svc.get('port')}"
                    h_live = hl_map.get(key_lbl)
                    det = (f"{'OK' if h_live[3] else 'ERR'} · {h_live[2]}") if h_live else f"En reposo ({svc.get('path', '/')})"
                    al = "ON" if svc.get("alert_enabled", True) else "OFF"
                    store.append([f"local_svc:{idx}", svc.get("icon_name", "system-run"), svc.get("name", ""), _cat_label(c_id), f"127.0.0.1:{svc.get('port', '')}", det, al])

        def get_selected_id() -> str | None:
            sel = tree.get_selection()
            model, it = sel.get_selected()
            return model.get_value(it, 0) if it else None

        def update_detail_panel(*_args):
            for c in list(detail_box.get_children()):
                detail_box.remove(c)
            rid = get_selected_id()
            if not rid:
                detail_box.pack_start(Gtk.Label(label="Selecciona un Host para ver todos sus ítems monitoreados en vivo.", xalign=0), False, False, 0)
                detail_box.show_all()
                return

            local_d, cloud_d, web_map, hl_map, srv_map, disk_map = _live_maps()
            parts = rid.split(":")
            kind = parts[0]

            if kind == "host_local":
                items = [
                    ("CPU", f"{local_d.get('cpu_pct', 0):.1f}% ({local_d.get('temp_c', '-')}°C)"),
                    ("RAM", f"{local_d.get('mem_pct', 0):.0f}% ({local_d.get('mem_used', 0):.1f}/{local_d.get('mem_tot', 0):.1f} GB)"),
                    ("IP Local", str(local_d.get("ip_str", "-"))),
                ]
                if local_d.get("gpu"):
                    items.append(("GPU", local_d["gpu"].get("text", "-")))
                for d_lbl, d_pct, d_free in local_d.get("disks", []):
                    items.append((f"Disco: {d_lbl}", f"{d_pct:.0f}% ({d_free:.0f}G libres)"))
                if local_d.get("rclone_info"):
                    rc = local_d["rclone_info"]
                    items.append((rc[0], "ON (mounted)" if (rc[1] and rc[2]) else ("ON" if rc[1] else "OFF")))
                for k, v in items:
                    detail_box.pack_start(KVRow(k, v), False, False, 0)
            elif kind == "aws_primary":
                aws = cloud_d.get("aws") or {}
                inst = aws.get("inst", ("-", "-"))
                cpu = aws.get("cpu") or [0, 0]
                vps = aws.get("vps") or {}
                for k, v in [
                    ("Instancia", f"{inst[0]} ({inst[1]})"),
                    ("AutoSnapshot", str(aws.get("snap", "-"))),
                    ("CPU (avg / max)", f"{cpu[0]:.1f}% / {cpu[1]:.1f}%"),
                    ("RAM / Disco", f"{vps.get('mem_used', '?')}/{vps.get('mem_tot', '?')} MB · {vps.get('df_used', '?')}/{vps.get('df_tot', '?')}G ({vps.get('df_pct', '?')})"),
                ]:
                    detail_box.pack_start(KVRow(k, v), False, False, 0)
                for cname, healthy, cst in vps.get("containers", []):
                    col = SEVERITY_COLORS["ok"] if healthy else SEVERITY_COLORS["disaster"]
                    detail_box.pack_start(KVRow(f"  Docker: {cname}", cst, col), False, False, 0)
            elif kind == "web":
                s = targets["cloud"][int(parts[1])]
                host = s.get("ssl_host") or s.get("base_url", "").replace("https://", "").replace("http://", "").split("/")[0]
                w_live = web_map.get(host)
                detail_box.pack_start(KVRow("URL Base", s.get("base_url", "")), False, False, 0)
                if w_live:
                    for dk, dv, is_m in w_live[4]:
                        detail_box.pack_start(KVRow(dk, str(dv), is_markup=bool(is_m)), False, False, 0)
            elif kind == "local_svc":
                svc = targets["local_services"][int(parts[1])]
                key_lbl = f"{svc.get('name')} :{svc.get('port')}"
                h_live = hl_map.get(key_lbl)
                detail_box.pack_start(KVRow("Endpoint", f"http://127.0.0.1:{svc.get('port')}{svc.get('path', '/')}"), False, False, 0)
                if h_live:
                    for dk, dv, is_m in h_live[4]:
                        detail_box.pack_start(KVRow(dk, str(dv), is_markup=bool(is_m)), False, False, 0)
                else:
                    detail_box.pack_start(KVRow("Estado", "Puerto cerrado / en reposo"), False, False, 0)
            elif kind == "srv":
                srv = targets["servers"][int(parts[1])]
                sl = srv_map.get(srv.get("name", ""))
                detail_box.pack_start(KVRow("Conexión", f"{srv.get('provider', 'ssh')} · {srv.get('ssh_user', 'ubuntu')}@{srv.get('host', '')}"), False, False, 0)
                if sl and sl.get("ok"):
                    svps = sl.get("vps") or {}
                    detail_box.pack_start(KVRow("RAM / Disco", f"{svps.get('mem_used', '?')}/{svps.get('mem_tot', '?')} MB · {svps.get('df_pct', '?')}"), False, False, 0)
                    for cname, healthy, cst in svps.get("containers", []):
                        col = SEVERITY_COLORS["ok"] if healthy else SEVERITY_COLORS["disaster"]
                        detail_box.pack_start(KVRow(f"  Docker: {cname}", cst, col), False, False, 0)
                else:
                    detail_box.pack_start(KVRow("Estado", "Sin conexión SSH"), False, False, 0)
            elif kind == "host_conn":
                cd = cloud_d.get("connectivity") or {}
                lk = cd.get("link") or {}
                if lk.get("type") == "ethernet":
                    sp = f" · {lk['speed_mbps']} Mbps" if lk.get("speed_mbps") else ""
                    st_lk = "Conectado" if cd.get("link_ok", True) else "Cable desconectado"
                    detail_box.pack_start(KVRow(f"Cableado ({lk.get('iface')})", f"{st_lk}{sp}"), False, False, 0)
                elif cd.get("wifi"):
                    wf = cd["wifi"]
                    detail_box.pack_start(KVRow(f"Wi-Fi ({wf['iface']})", f"{wf['pct']}% ({wf['dbm']:.0f} dBm)"), False, False, 0)
                else:
                    detail_box.pack_start(KVRow("Enlace activo", "Sin enlace de red"), False, False, 0)
                detail_box.pack_start(KVRow("Gateway / Router", f"{cd.get('gateway_ip', '-')} ({'OK ' + str(cd.get('gateway_ms')) + 'ms' if cd.get('gateway_ok') else 'OFF'})"), False, False, 0)
                sys_set = set(cd.get("system_dns") or [])
                for pip, pms in (cd.get("probes") or {}).items():
                    tag = "DNS Equipo" if pip in sys_set else "Respaldo"
                    detail_box.pack_start(KVRow(f"{tag} ({pip})", f"{pms}ms" if pms is not None else "OFF"), False, False, 0)
                detail_box.pack_start(KVRow(f"Resolución ({cd.get('dns_domain', 'cloudflare.com')})", f"OK ({cd.get('dns_ms')}ms)" if cd.get("dns_ok") else "ERROR"), False, False, 0)
            detail_box.show_all()

        def open_categories_dialog(*_args):
            dlg = Gtk.Dialog(title="Categorías y Templates", transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_button("Cerrar", Gtk.ResponseType.CLOSE)
            dlg.set_default_size(500, 360)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            vb.set_border_width(12)
            dlg.get_content_area().pack_start(vb, True, True, 0)

            c_store = Gtk.ListStore(str, str, str, str)
            c_tree = Gtk.TreeView(model=c_store)
            for ci, ct in enumerate(["Nombre", "Template", "Triggers"]):
                col = Gtk.TreeViewColumn(ct, Gtk.CellRendererText(), text=ci + 1)
                col.set_resizable(True)
                col.set_expand(ci < 2)
                c_tree.append_column(col)

            def reload_cats():
                c_store.clear()
                for cid, cinfo in categories.items():
                    c_store.append([cid, f"{cinfo.get('icon', '•')} {cinfo.get('name', cid)}", cinfo.get("template", ""), ", ".join(cinfo.get("default_triggers", []))])

            reload_cats()
            c_sw = Gtk.ScrolledWindow()
            c_sw.set_min_content_height(180)
            c_sw.add(c_tree)
            vb.pack_start(c_sw, True, True, 0)

            add_f = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            e_name = Gtk.Entry()
            e_name.set_placeholder_text("Nueva categoría (ej. Bases de Datos)")
            e_tpl = Gtk.Entry()
            e_tpl.set_placeholder_text("Template (ej. PostgreSQL + Redis)")
            b_add_c = Gtk.Button(label="+ Crear")

            def on_add_cat(_b):
                nm = e_name.get_text().strip()
                if not nm:
                    return
                cid = nm.lower().replace(" ", "_")
                categories[cid] = {
                    "name": nm,
                    "template": e_tpl.get_text().strip() or "Custom Template",
                    "icon": "◈",
                    "default_triggers": ["endpoint_down", "latency_ms"],
                }
                self.controller.cfg.save_targets()
                e_name.set_text("")
                e_tpl.set_text("")
                reload_cats()
                rebuild_cat_combo(cat_combo.get_active_id() or "all")

            b_add_c.connect("clicked", on_add_cat)
            add_f.pack_start(e_name, True, True, 0)
            add_f.pack_start(e_tpl, True, True, 0)
            add_f.pack_end(b_add_c, False, False, 0)
            vb.pack_start(add_f, False, False, 0)
            dlg.show_all()
            dlg.run()
            dlg.destroy()

        def open_add_host_dialog(*_args):
            dlg = Gtk.Dialog(title="Agregar nuevo Host", transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_button("Cancelar", Gtk.ResponseType.CANCEL)
            dlg.add_button("Agregar Host", Gtk.ResponseType.OK)
            dlg.set_default_size(460, 290)
            vb = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            vb.set_border_width(12)
            dlg.get_content_area().pack_start(vb, True, True, 0)

            type_combo = Gtk.ComboBoxText()
            type_combo.append("web", "🌐 Sitio Web / API (HTTPS + SSL)")
            type_combo.append("srv", "☁ Servidor Remoto (SSH / Azure / GCP / VPS)")
            type_combo.append("local_svc", "⚙ Servicio Local (Puerto TCP / HTTP)")
            type_combo.append("disk", "💾 Disco / Partición Local (PC Local)")
            type_combo.set_active_id("web")
            vb.pack_start(type_combo, False, False, 0)

            g = Gtk.Grid(column_spacing=10, row_spacing=8)
            vb.pack_start(g, True, True, 0)

            lbl1, e1 = Gtk.Label(xalign=0), Gtk.Entry()
            lbl2, e2 = Gtk.Label(xalign=0), Gtk.Entry()
            lbl3, e3 = Gtk.Label(xalign=0), Gtk.Entry()
            lbl4, e4 = Gtk.Label(xalign=0), Gtk.Entry()
            for r_i, (lb, en) in enumerate([(lbl1, e1), (lbl2, e2), (lbl3, e3), (lbl4, e4)]):
                en.set_hexpand(True)
                g.attach(lb, 0, r_i, 1, 1)
                g.attach(en, 1, r_i, 1, 1)

            def sync_fields(*_a):
                hk = type_combo.get_active_id()
                if hk == "web":
                    lbl1.set_text("Nombre:")
                    e1.set_placeholder_text("Ej. Mi Portal")
                    lbl2.set_text("URL Base:")
                    e2.set_placeholder_text("https://midominio.com")
                    lbl3.set_text("Endpoint inicial:")
                    e3.set_placeholder_text("/health (opcional)")
                    lbl4.hide()
                    e4.hide()
                elif hk == "srv":
                    lbl1.set_text("Nombre:")
                    e1.set_placeholder_text("Ej. Azure Prod")
                    lbl2.set_text("Host / IP:")
                    e2.set_placeholder_text("20.10.x.x o dominio")
                    lbl3.set_text("Proveedor:")
                    e3.set_placeholder_text("ssh / azure / gcp / vps")
                    lbl4.show()
                    e4.show()
                    lbl4.set_text("Usuario SSH:")
                    e4.set_placeholder_text("ubuntu")
                elif hk == "local_svc":
                    lbl1.set_text("Nombre:")
                    e1.set_placeholder_text("Ej. Chipter API")
                    lbl2.set_text("Puerto TCP:")
                    e2.set_placeholder_text("8001")
                    lbl3.set_text("Ruta HTTP:")
                    e3.set_placeholder_text("/health")
                    lbl4.hide()
                    e4.hide()
                else:
                    lbl1.set_text("Etiqueta:")
                    e1.set_placeholder_text("Ej. Backup SSD")
                    lbl2.set_text("Ruta montaje:")
                    e2.set_placeholder_text("/mnt/backup")
                    lbl3.hide()
                    e3.hide()
                    lbl4.hide()
                    e4.hide()
                lbl3.set_visible(hk != "disk")
                e3.set_visible(hk != "disk")

            type_combo.connect("changed", sync_fields)
            dlg.show_all()
            sync_fields()

            if dlg.run() == Gtk.ResponseType.OK:
                hk = type_combo.get_active_id()
                v1, v2, v3, v4 = e1.get_text().strip(), e2.get_text().strip(), e3.get_text().strip(), e4.get_text().strip()
                if v1 and v2:
                    if hk == "web":
                        eps = [{"path": "/", "label": "Web", "alert_enabled": True}]
                        if v3:
                            p = v3 if v3.startswith("/") else "/" + v3
                            eps.append({"path": p, "label": p, "kind": "http", "alert_enabled": True})
                        targets.setdefault("cloud", []).append(
                            {"id": v1.lower().replace(" ", "_"), "name": v1, "base_url": v2.rstrip("/"), "category": "web_api", "alert_enabled": True, "endpoints": eps}
                        )
                    elif hk == "srv":
                        targets.setdefault("servers", []).append(
                            {"name": v1, "host": v2, "provider": v3 or "ssh", "ssh_user": v4 or "ubuntu", "category": "remote_server", "enabled": True, "alert_enabled": True}
                        )
                    elif hk == "local_svc" and v2.isdigit():
                        p = (v3 or "/")
                        if not p.startswith("/"):
                            p = "/" + p
                        targets.setdefault("local_services", []).append(
                            {"name": v1, "port": int(v2), "path": p, "category": "local_service", "alert_enabled": True}
                        )
                    elif hk == "disk":
                        targets.setdefault("local_disks", []).append(
                            {"label": v1, "path": v2, "alert_enabled": True}
                        )
                    self.controller.cfg.save_targets()
                    refresh_table()
                    self.controller._trigger_cloud_refresh(force_aws=True)
            dlg.destroy()

        def open_edit_dialog(*_args):
            rid = get_selected_id()
            if not rid:
                return
            parts = rid.split(":")
            kind = parts[0]
            local_d, cloud_d, web_map, hl_map, srv_map, disk_map = _live_maps()

            dlg = Gtk.Dialog(title="Editar Host — Conexión, Ítems y Triggers", transient_for=self, flags=Gtk.DialogFlags.MODAL)
            dlg.add_button("Cancelar", Gtk.ResponseType.CANCEL)
            dlg.add_button("Guardar", Gtk.ResponseType.OK)
            dlg.set_default_size(640, 480)
            nb = Gtk.Notebook()
            dlg.get_content_area().pack_start(nb, True, True, 4)

            # Tab 1: Conexión y Template
            t1 = Gtk.Grid(column_spacing=10, row_spacing=8)
            t1.set_border_width(12)
            fields: dict[str, Gtk.Entry] = {}
            r_idx = 0

            def add_e(k: str, lbl: str, val: str):
                nonlocal r_idx
                t1.attach(Gtk.Label(label=lbl, xalign=0), 0, r_idx, 1, 1)
                e = Gtk.Entry(text=str(val))
                e.set_hexpand(True)
                t1.attach(e, 1, r_idx, 1, 1)
                fields[k] = e
                r_idx += 1

            item_ref: dict = {}
            tpl_keys: list[str] = ["cpu_pct", "ram_pct", "disk_pct"]
            aws_enabled_chk: Gtk.CheckButton | None = None
            sys_dns_chk: Gtk.CheckButton | None = None
            default_cat = "local_workstation"
            default_icon = "computer"

            if kind == "host_local":
                item_ref = targets.setdefault("local_host", {"name": "PC Local", "icon_name": "computer", "category": "local_workstation"})
                add_e("name", "Nombre:", item_ref.get("name", "PC Local"))
                tpl_keys = ["cpu_pct", "ram_pct", "disk_pct"]
            elif kind == "aws_primary":
                import shutil
                item_ref = targets.setdefault("aws", {})
                default_cat = "remote_server"
                default_icon = "weather-few-clouds"
                cli_ok = bool(shutil.which("aws") or os.path.exists(os.path.expanduser("~/.local/bin/aws")))
                t1.attach(Gtk.Label(label="AWS CLI:", xalign=0), 0, 0, 1, 1)
                t1.attach(Gtk.Label(label="✓ Detectado" if cli_ok else "⚠ No instalado", xalign=0), 1, 0, 1, 1)
                aws_enabled_chk = Gtk.CheckButton(label="Habilitar AWS Lightsail")
                aws_enabled_chk.set_active(bool(item_ref.get("enabled", False)))
                t1.attach(aws_enabled_chk, 0, 1, 2, 1)
                r_idx = 2
                add_e("name", "Nombre:", item_ref.get("name") or item_ref.get("instance_name", "AWS"))
                add_e("region", "Región:", item_ref.get("region", "us-east-1"))
                add_e("instance_name", "Instancia:", item_ref.get("instance_name", ""))
                add_e("profile", "Perfil AWS (--profile):", item_ref.get("profile", ""))
                tpl_keys = ["ram_pct", "disk_pct"]
            elif kind == "web":
                item_ref = targets["cloud"][int(parts[1])]
                default_cat = "web_api"
                default_icon = "web-browser"
                add_e("name", "Nombre:", item_ref.get("name", ""))
                add_e("base_url", "URL Base:", item_ref.get("base_url", ""))
                add_e("ssl_host", "Host SSL (opcional):", item_ref.get("ssl_host", ""))
                add_e("timeout", "Timeout (seg):", str(item_ref.get("timeout", 8.0)))
                tpl_keys = ["ssl_days", "latency_ms"]
            elif kind == "local_svc":
                item_ref = targets["local_services"][int(parts[1])]
                default_cat = "local_service"
                default_icon = "system-run"
                add_e("name", "Servicio:", item_ref.get("name", ""))
                add_e("port", "Puerto:", str(item_ref.get("port", "")))
                add_e("path", "Ruta HTTP:", item_ref.get("path", "/"))
                add_e("timeout", "Timeout (seg):", str(item_ref.get("timeout", 2.0)))
                tpl_keys = ["latency_ms"]
            elif kind == "srv":
                item_ref = targets["servers"][int(parts[1])]
                default_cat = "remote_server"
                default_icon = "network-server"
                add_e("name", "Nombre:", item_ref.get("name", ""))
                add_e("provider", "Proveedor:", item_ref.get("provider", "ssh"))
                add_e("host", "Host / IP:", item_ref.get("host", ""))
                add_e("port", "Puerto SSH:", str(item_ref.get("port", 22)))
                add_e("ssh_user", "Usuario SSH:", item_ref.get("ssh_user", "ubuntu"))
                add_e("ssh_key", "Llave SSH:", item_ref.get("ssh_key", ""))
                add_e("timeout", "Timeout (seg):", str(item_ref.get("timeout", 5.0)))
                tpl_keys = ["ram_pct", "disk_pct"]
            elif kind == "host_conn":
                item_ref = targets.setdefault("connectivity", {"enabled": True, "name": "Internet / ISP & Wi-Fi", "use_system_dns": True, "dns_probes": ["1.1.1.1", "8.8.8.8"], "dns_test_domain": "cloudflare.com", "check_wifi": True})
                default_cat = "connectivity"
                default_icon = "network-server"
                add_e("name", "Nombre:", item_ref.get("name", "Internet / ISP & Wi-Fi"))
                sys_dns_chk = Gtk.CheckButton(label="Usar DNS configurado del equipo como principal")
                sys_dns_chk.set_active(bool(item_ref.get("use_system_dns", True)))
                t1.attach(Gtk.Label(label="DNS del equipo:", xalign=0), 0, r_idx, 1, 1)
                t1.attach(sys_dns_chk, 1, r_idx, 1, 1)
                r_idx += 1
                add_e("dns_probes_csv", "DNS respaldo / ISP (coma):", ", ".join(item_ref.get("dns_probes", ["1.1.1.1", "8.8.8.8"])))
                add_e("dns_test_domain", "Dominio prueba DNS:", item_ref.get("dns_test_domain", "cloudflare.com"))
                add_e("timeout_sec", "Timeout sondas (seg):", str(item_ref.get("timeout_sec", 2.0)))
                tpl_keys = ["wifi_signal", "isp_latency_ms"]

            # Editable Category & System Icon Picker for ANY host
            t1.attach(Gtk.Label(label="Categoría:", xalign=0), 0, r_idx, 1, 1)
            hcat_cb = Gtk.ComboBoxText()
            for cid, cinfo in categories.items():
                hcat_cb.append(cid, f"{cinfo.get('icon', '•')} {cinfo.get('name', cid)}")
            hcat_cb.set_active_id(item_ref.get("category", default_cat))
            t1.attach(hcat_cb, 1, r_idx, 1, 1)
            r_idx += 1

            sys_icons = [
                ("computer", "Equipo"),
                ("network-server", "Servidor"),
                ("web-browser", "Sitio Web"),
                ("system-run", "Servicio"),
                ("weather-few-clouds", "Cloud"),
                ("folder-remote", "Remoto"),
                ("drive-harddisk", "Disco"),
                ("security-high", "Seguridad"),
                ("utilities-terminal", "SSH / Terminal"),
            ]
            icon_store = Gtk.ListStore(str, str)
            for iname, ilbl in sys_icons:
                icon_store.append([iname, ilbl])
            t1.attach(Gtk.Label(label="Icono (sistema):", xalign=0), 0, r_idx, 1, 1)
            icon_cb = Gtk.ComboBox(model=icon_store)
            r_pb = Gtk.CellRendererPixbuf()
            r_tx = Gtk.CellRendererText()
            icon_cb.pack_start(r_pb, False)
            icon_cb.pack_start(r_tx, True)
            icon_cb.add_attribute(r_pb, "icon-name", 0)
            icon_cb.add_attribute(r_tx, "text", 1)
            cur_icon = item_ref.get("icon_name", default_icon)
            for i_i, (iname, _) in enumerate(sys_icons):
                if iname == cur_icon:
                    icon_cb.set_active(i_i)
                    break
            if icon_cb.get_active() < 0:
                icon_cb.set_active(0)
            t1.attach(icon_cb, 1, r_idx, 1, 1)
            r_idx += 1

            # Assign & accumulate templates (keeping Base Sihiza HUD separate)
            tpl_dir_local = os.path.join(self.controller.cfg.cfg_dir, "templates")
            os.makedirs(tpl_dir_local, exist_ok=True)
            tpl_files = [fn for fn in sorted(os.listdir(tpl_dir_local)) if fn.lower().endswith((".xml", ".json", ".yaml", ".yml"))]
            extra_templates: list[str] = list(item_ref.get("extra_templates") or [])
            if item_ref.get("template_file") and item_ref["template_file"] not in extra_templates:
                extra_templates.append(item_ref["template_file"])

            t1.attach(Gtk.Label(label="Template Original:", xalign=0), 0, r_idx, 1, 1)
            t1.attach(Gtk.Label(label="Predeterminado de Sihiza HUD (siempre activo)", xalign=0), 1, r_idx, 1, 1)
            r_idx += 1

            t1.attach(Gtk.Label(label="Templates Adicionales:", xalign=0), 0, r_idx, 1, 1)
            tpl_vbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            tpl_store = Gtk.ListStore(str)
            for et in extra_templates:
                tpl_store.append([et])
            tpl_tree = Gtk.TreeView(model=tpl_store)
            tpl_tree.set_headers_visible(False)
            tpl_tree.append_column(Gtk.TreeViewColumn("Template", Gtk.CellRendererText(), text=0))
            tpl_sw = Gtk.ScrolledWindow()
            tpl_sw.set_min_content_height(64)
            tpl_sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            tpl_sw.add(tpl_tree)
            tpl_vbox.pack_start(tpl_sw, False, False, 0)

            tpl_hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            tpl_cb = Gtk.ComboBoxText()
            for fn in tpl_files:
                tpl_cb.append(fn, f"📄 {fn}")
            for bt in _zbx().BUILTIN_TEMPLATES:
                tpl_cb.append(f"builtin:{bt['id']}", f"⚡ {bt['name']}")
            if len(tpl_files) + len(_zbx().BUILTIN_TEMPLATES) > 0:
                tpl_cb.set_active(0)
            btn_apply_host_tpl = Gtk.Button(label="+ Agregar")
            btn_rm_host_tpl = Gtk.Button(label="Quitar")
            tpl_msg = Gtk.Label(label="", xalign=0)
            tpl_hb.pack_start(tpl_cb, True, True, 0)
            tpl_hb.pack_start(btn_apply_host_tpl, False, False, 0)
            tpl_hb.pack_start(btn_rm_host_tpl, False, False, 0)
            tpl_vbox.pack_start(tpl_hb, False, False, 0)
            tpl_vbox.pack_start(tpl_msg, False, False, 0)
            t1.attach(tpl_vbox, 1, r_idx, 1, 1)

            t1_sc = Gtk.ScrolledWindow()
            t1_sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
            t1_sc.add(t1)
            nb.append_page(t1_sc, Gtk.Label(label="Conexión y Templates"))

            # Tab 2: Ítems del Host (Activo / Alerta / Origen) + Descubridor
            t2 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
            t2.set_border_width(10)
            # id, enabled, alert_enabled, item_name, target_key, source_tpl, live_val
            i_store = Gtk.ListStore(str, bool, bool, str, str, str, str)
            i_tree = Gtk.TreeView(model=i_store)

            def _toggle_item_col(col_idx: int, path_str: str):
                it = i_store.get_iter(path_str)
                iid = i_store.get_value(it, 0)
                new_val = not i_store.get_value(it, col_idx)
                i_store.set_value(it, col_idx, new_val)
                field_key = "enabled" if col_idx == 1 else "alert_enabled"
                if iid.startswith("ep:") and kind == "web":
                    idx_ep = int(iid.split(":", 1)[1])
                    if 0 <= idx_ep < len(item_ref.get("endpoints", [])):
                        item_ref["endpoints"][idx_ep][field_key] = new_val
                elif iid.startswith("disk:") and kind == "host_local":
                    idx_d = int(iid.split(":", 1)[1])
                    if 0 <= idx_d < len(targets.get("local_disks", [])):
                        targets["local_disks"][idx_d][field_key] = new_val
                elif iid.startswith("svc:"):
                    idx_s = int(iid.split(":", 1)[1])
                    if 0 <= idx_s < len(targets.get("local_services", [])):
                        targets["local_services"][idx_s][field_key] = new_val
                elif iid.startswith("conn:") and kind == "host_conn":
                    ck = iid.split(":", 1)[1]
                    if ck == "wifi" and col_idx == 1:
                        item_ref["check_wifi"] = new_val
                    elif ck == "sys_dns" and col_idx == 1:
                        item_ref["use_system_dns"] = new_val
                        if sys_dns_chk is not None:
                            sys_dns_chk.set_active(new_val)
                    elif col_idx == 2:
                        item_ref["alert_enabled"] = new_val
                elif col_idx == 2:
                    lbl_key = i_store.get_value(it, 3)
                    dis = set(self.controller.cfg.alerts.get("disabled_items", []))
                    if new_val:
                        dis.discard(lbl_key)
                    else:
                        dis.add(lbl_key)
                    self.controller.cfg.alerts["disabled_items"] = sorted(dis)

            r_en = Gtk.CellRendererToggle()
            r_en.connect("toggled", lambda _r, p: _toggle_item_col(1, p))
            c_en = Gtk.TreeViewColumn("Activo", r_en, active=1)
            i_tree.append_column(c_en)

            r_al = Gtk.CellRendererToggle()
            r_al.connect("toggled", lambda _r, p: _toggle_item_col(2, p))
            c_al = Gtk.TreeViewColumn("Alerta", r_al, active=2)
            i_tree.append_column(c_al)

            for ci, ct in enumerate(["Ítem", "Destino / Clave", "Origen", "Valor en vivo"]):
                col = Gtk.TreeViewColumn(ct, Gtk.CellRendererText(), text=ci + 3)
                col.set_resizable(True)
                col.set_expand(ci == 0)
                i_tree.append_column(col)

            def reload_host_items():
                i_store.clear()
                dis_set = set(self.controller.cfg.alerts.get("disabled_items", []))
                if kind == "host_local":
                    i_store.append(["m:cpu", True, "CPU" not in dis_set, "CPU", "/proc/stat", "Base", f"{local_d.get('cpu_pct', 0):.1f}%"])
                    i_store.append(["m:ram", True, "RAM" not in dis_set, "RAM", "/proc/meminfo", "Base", f"{local_d.get('mem_pct', 0):.0f}%"])
                    for idx, d in enumerate(targets.get("local_disks", [])):
                        lbl = d.get("label", d.get("name", ""))
                        dl = disk_map.get(lbl)
                        i_store.append([
                            f"disk:{idx}",
                            bool(d.get("enabled", True)),
                            bool(d.get("alert_enabled", True)),
                            f"Disco: {lbl}",
                            d.get("path", "/"),
                            d.get("source_tpl", "Base"),
                            f"{dl[1]:.0f}% ({dl[2]:.0f}G)" if dl else "-",
                        ])
                    for idx, svc in enumerate(targets.get("local_services", [])):
                        if svc.get("source_tpl"):
                            i_store.append([
                                f"svc:{idx}",
                                bool(svc.get("enabled", True)),
                                bool(svc.get("alert_enabled", True)),
                                svc.get("name", ""),
                                f"127.0.0.1:{svc.get('port')}{svc.get('path', '/')}",
                                svc.get("source_tpl", "Template"),
                                "HTTP",
                            ])
                elif kind == "web":
                    host = item_ref.get("ssl_host") or item_ref.get("base_url", "").replace("https://", "").replace("http://", "").split("/")[0]
                    w_live = web_map.get(host)
                    ep_live = {e["label"]: e for e in (w_live[5].get("endpoints", []) if w_live else [])}
                    for ei, ep in enumerate(item_ref.get("endpoints", [])):
                        el = ep_live.get(ep.get("label"))
                        val = (f"{'OK' if el['ok'] else 'ERR'} {el['ms']}ms") if el else (w_live[2] if (w_live and ep.get("path") == "/") else "-")
                        i_store.append([
                            f"ep:{ei}",
                            bool(ep.get("enabled", True)),
                            bool(ep.get("alert_enabled", True)),
                            ep.get("label", ep.get("path")),
                            ep.get("path", "/"),
                            ep.get("source_tpl", "Base"),
                            val,
                        ])
                elif kind == "aws_primary":
                    vps = (cloud_d.get("aws") or {}).get("vps") or {}
                    for cname, healthy, cst in vps.get("containers", []):
                        lbl = f"Docker: {cname}"
                        i_store.append([f"c:{cname}", True, lbl not in dis_set, lbl, "docker ps", "Base", cst])
                elif kind == "local_svc":
                    i_store.append([
                        f"svc:{idx_str}",
                        bool(item_ref.get("enabled", True)),
                        bool(item_ref.get("alert_enabled", True)),
                        item_ref.get("name", ""),
                        f"127.0.0.1:{item_ref.get('port')}{item_ref.get('path', '/')}",
                        item_ref.get("source_tpl", "Base"),
                        "HTTP",
                    ])
                elif kind == "srv":
                    sl = srv_map.get(item_ref.get("name", ""))
                    for cname, healthy, cst in (sl.get("vps") or {}).get("containers", []) if sl else []:
                        lbl = f"Docker: {cname}"
                        i_store.append([f"c:{cname}", True, lbl not in dis_set, lbl, "ssh", "Base", cst])
                elif kind == "host_conn":
                    cd = cloud_d.get("connectivity") or {}
                    lk = cd.get("link") or {}
                    al_c = bool(item_ref.get("alert_enabled", True))
                    i_store.append(["conn:wifi", bool(item_ref.get("check_wifi", True)), al_c, "Enlace / Wi-Fi", str(lk.get("iface") or "auto"), "Base", lk.get("type", "-")])
                    i_store.append(["conn:gw", True, al_c, "Gateway / Router", str(cd.get("gateway_ip") or "auto"), "Base", f"{cd.get('gateway_ms')}ms" if cd.get("gateway_ms") is not None else "-"])
                    i_store.append(["conn:sys_dns", bool(item_ref.get("use_system_dns", True)), al_c, "DNS del Equipo", ", ".join(cd.get("system_dns") or ["auto"]), "Base", "OK" if cd.get("system_dns_ok", True) else "ERR"])
                    i_store.append(["conn:res", True, al_c, "Resolución DNS", item_ref.get("dns_test_domain", "cloudflare.com"), "Base", f"{cd.get('dns_ms')}ms" if cd.get("dns_ms") is not None else "-"])

            reload_host_items()
            i_sw = Gtk.ScrolledWindow()
            i_sw.set_min_content_height(210)
            i_sw.add(i_tree)
            t2.pack_start(i_sw, True, True, 0)

            i_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            disc_lbl = Gtk.Label(label="", xalign=1)
            btn_disc_host = Gtk.Button(label="🔍 Descubrir ítems")

            def on_disc_host(_b):
                disc_lbl.set_text("Escaneando...")

                def worker():
                    found = discover_host_items(kind, item_ref)

                    def apply_found():
                        added_n = 0
                        if kind == "web":
                            for it in found:
                                item_ref.setdefault("endpoints", []).append(
                                    {"label": it["label"], "path": it["path"], "kind": "http", "alert_enabled": True}
                                )
                                added_n += 1
                        elif kind == "host_local":
                            ex_d = {d.get("path") for d in targets.get("local_disks", [])}
                            for it in found:
                                if it["kind"] == "disk" and it["path"] not in ex_d:
                                    targets.setdefault("local_disks", []).append({"label": it["label"], "path": it["path"], "alert_enabled": True})
                                    added_n += 1
                        disc_lbl.set_text(f"Descubiertos: {len(found)} ({added_n} agregados)")
                        reload_host_items()
                        return False

                    GLib.idle_add(apply_found)

                threading.Thread(target=worker, daemon=True).start()

            btn_disc_host.connect("clicked", on_disc_host)
            i_bar.pack_start(btn_disc_host, False, False, 0)

            if kind in ("web", "host_local"):
                e_new_p = Gtk.Entry()
                e_new_p.set_placeholder_text("/metrics" if kind == "web" else "/mnt/datos")
                b_new_i = Gtk.Button(label="+ Ítem")
                b_rm_i = Gtk.Button(label="Quitar ítem")

                def add_sub(_b):
                    val = e_new_p.get_text().strip()
                    if not val:
                        return
                    if kind == "web":
                        p = val if val.startswith("/") else "/" + val
                        item_ref.setdefault("endpoints", []).append({"label": p, "path": p, "kind": "http", "alert_enabled": True})
                    else:
                        targets.setdefault("local_disks", []).append({"label": os.path.basename(val) or val, "path": val, "alert_enabled": True})
                    e_new_p.set_text("")
                    reload_host_items()

                def rm_sub(_b):
                    sel = i_tree.get_selection()
                    m, it = sel.get_selected()
                    if not it:
                        return
                    sid = m.get_value(it, 0)
                    if sid.startswith("ep:"):
                        idx_e = int(sid.split(":")[1])
                        if item_ref["endpoints"][idx_e].get("path") != "/":
                            item_ref["endpoints"].pop(idx_e)
                    elif sid.startswith("disk:"):
                        targets["local_disks"].pop(int(sid.split(":")[1]))
                    reload_host_items()

                b_new_i.connect("clicked", add_sub)
                b_rm_i.connect("clicked", rm_sub)
                i_bar.pack_start(e_new_p, True, True, 0)
                i_bar.pack_start(b_new_i, False, False, 0)
                i_bar.pack_start(b_rm_i, False, False, 0)

            disc_lbl = Gtk.Label(label="", xalign=0)
            disc_lbl.set_ellipsize(Pango.EllipsizeMode.END)
            t2.pack_start(i_bar, False, False, 0)
            t2.pack_start(disc_lbl, False, False, 0)
            nb.append_page(t2, Gtk.Label(label="Ítems del Host"))

            # Tab 3: Triggers / Alertas del Host (por Template)
            t3 = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
            t3.set_border_width(12)
            al_chk = Gtk.CheckButton(label="Activar alertas para este Host")
            al_chk.set_active(bool(item_ref.get("alert_enabled", True)))
            t3.pack_start(al_chk, False, False, 0)

            trig_grid = Gtk.Grid(column_spacing=10, row_spacing=8)
            rules_ref = self.controller.cfg.alerts.setdefault("rules", {})
            host_rule = item_ref.setdefault("alert_rule", {})
            rule_spins: list[tuple[str, str, Gtk.SpinButton]] = []
            for ri, rk in enumerate(tpl_keys):
                base_r = rules_ref.get(rk, {"warning": 75, "high": 88, "disaster": 96})
                ov_r = host_rule.get(rk, {})
                trig_grid.attach(Gtk.Label(label=f"Trigger {rk}:", xalign=0), 0, ri, 1, 1)
                hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
                for lvl in ("warning", "high", "disaster"):
                    sp = Gtk.SpinButton.new_with_range(1, 10000, 1)
                    sp.set_value(float(ov_r.get(lvl, base_r.get(lvl, 80))))
                    sp.set_tooltip_text(lvl)
                    hb.pack_start(sp, False, False, 0)
                    rule_spins.append((rk, lvl, sp))
                trig_grid.attach(hb, 1, ri, 1, 1)
            t3.pack_start(trig_grid, False, False, 0)
            nb.append_page(t3, Gtk.Label(label="Triggers y Alertas"))

            def on_apply_host_tpl(_b):
                fn = tpl_cb.get_active_id()
                if not fn:
                    return
                try:
                    if fn.startswith("builtin:"):
                        bid = fn.split(":", 1)[1]
                        path_to_load = _zbx().install_builtin_template(bid, self.controller.cfg.cfg_dir)
                        fn = os.path.basename(path_to_load)
                    else:
                        path_to_load = os.path.join(tpl_dir_local, fn)
                    imp = _zbx().import_zabbix_file(path_to_load)
                    if fn not in extra_templates:
                        extra_templates.append(fn)
                        tpl_store.append([fn])
                    # Apply triggers from template to this host
                    for rk, rv in imp.get("rules", {}).items():
                        host_rule.setdefault(rk, {}).update(rv)
                        for r_k, lvl, sp in rule_spins:
                            if r_k == rk and lvl in rv:
                                sp.set_value(float(rv[lvl]))
                    # Apply endpoints if this host is a web site (no duplicates)
                    if kind == "web":
                        ex_p = {e.get("path") for e in item_ref.get("endpoints", [])}
                        for w in imp.get("cloud", []):
                            for ep in w.get("endpoints", []):
                                if ep.get("path") not in ex_p:
                                    ep_new = dict(ep)
                                    ep_new.setdefault("enabled", True)
                                    ep_new.setdefault("alert_enabled", True)
                                    ep_new["source_tpl"] = fn
                                    item_ref.setdefault("endpoints", []).append(ep_new)
                                    ex_p.add(ep.get("path"))
                    elif kind in ("host_local", "srv", "aws_primary"):
                        ex_ports = {int(sv.get("port", 0)) for sv in targets.get("local_services", []) if str(sv.get("port", "")).isdigit()}
                        for sv in imp.get("local_services", []):
                            if int(sv.get("port", 0)) not in ex_ports:
                                sv_new = dict(sv)
                                sv_new.setdefault("enabled", True)
                                sv_new.setdefault("alert_enabled", True)
                                sv_new["source_tpl"] = fn
                                targets.setdefault("local_services", []).append(sv_new)
                                ex_ports.add(int(sv.get("port", 0)))
                    reload_host_items()
                    tpl_msg.set_text(f"✓ Agregado: {fn}")
                except Exception as exc:
                    tpl_msg.set_text(f"Error: {str(exc)[:45]}")

            def on_rm_host_tpl(_b):
                sel = tpl_tree.get_selection()
                model, it = sel.get_selected()
                if not it:
                    return
                fn = model.get_value(it, 0)
                if fn in extra_templates:
                    extra_templates.remove(fn)
                tpl_store.remove(it)
                if kind == "web":
                    item_ref["endpoints"] = [e for e in item_ref.get("endpoints", []) if e.get("source_tpl") != fn]
                elif kind in ("host_local", "srv", "aws_primary"):
                    targets["local_services"] = [s for s in targets.get("local_services", []) if s.get("source_tpl") != fn]
                reload_host_items()
                tpl_msg.set_text(f"Quitado: {fn}")

            btn_apply_host_tpl.connect("clicked", on_apply_host_tpl)
            btn_rm_host_tpl.connect("clicked", on_rm_host_tpl)

            dlg.show_all()
            if dlg.run() == Gtk.ResponseType.OK:
                item_ref["extra_templates"] = extra_templates
                item_ref["template_file"] = extra_templates[0] if extra_templates else ""
                if sys_dns_chk is not None:
                    item_ref["use_system_dns"] = sys_dns_chk.get_active()
                if hcat_cb.get_active_id():
                    item_ref["category"] = hcat_cb.get_active_id()
                it_icon = icon_cb.get_active_iter()
                if it_icon:
                    item_ref["icon_name"] = icon_store.get_value(it_icon, 0)
                if aws_enabled_chk is not None:
                    item_ref["enabled"] = aws_enabled_chk.get_active()
                for k, w in fields.items():
                    txt = w.get_text().strip()
                    if k == "dns_probes_csv":
                        item_ref["dns_probes"] = [x.strip() for x in txt.split(",") if x.strip()]
                    elif k == "port" and txt.isdigit():
                        item_ref[k] = int(txt)
                    elif k in ("timeout", "timeout_sec"):
                        try:
                            item_ref[k] = max(0.5, float(txt))
                        except ValueError:
                            pass
                    else:
                        item_ref[k] = txt
                if kind not in ("host_local", "aws_primary"):
                    item_ref["alert_enabled"] = al_chk.get_active()
                for rk, lvl, sp in rule_spins:
                    if kind == "host_local":
                        rules_ref.setdefault(rk, {})[lvl] = float(sp.get_value())
                    else:
                        host_rule.setdefault(rk, {})[lvl] = float(sp.get_value())
                self.controller.cfg.save_targets()
                self.controller.cfg.save_alerts()
                self.controller.alert_engine.update_cfg(self.controller.cfg.alerts)
                refresh_table()
                update_detail_panel()
                self.controller._trigger_cloud_refresh(force_aws=True)
            dlg.destroy()

        def on_test_sel(_b):
            rid = get_selected_id()
            if not rid:
                return
            parts = rid.split(":")
            kind = parts[0]
            if kind == "web":
                url = targets["cloud"][int(parts[1])].get("base_url", "")
            elif kind == "local_svc":
                svc = targets["local_services"][int(parts[1])]
                url = f"http://127.0.0.1:{svc.get('port')}{svc.get('path', '/')}"
            else:
                status_lbl.set_text("Usa Editar Host → Descubrir para probar este host")
                return
            status_lbl.set_text("...")

            def worker():
                ok, code, ms, _ = check_http(url, timeout=4.0)
                GLib.idle_add(status_lbl.set_text, f"OK {code} ({ms}ms)" if ok else f"ERR {code}")

            threading.Thread(target=worker, daemon=True).start()

        def on_del_sel(_b):
            rid = get_selected_id()
            if not rid or rid in ("host_local", "aws_primary"):
                return
            parts = rid.split(":")
            kind = parts[0]
            if kind == "web":
                targets["cloud"].pop(int(parts[1]))
            elif kind == "local_svc":
                targets["local_services"].pop(int(parts[1]))
            elif kind == "srv":
                targets["servers"].pop(int(parts[1]))
            self.controller.cfg.save_targets()
            refresh_table()
            update_detail_panel()

        def on_import(_b):
            dlg = Gtk.FileChooserDialog(title="Importar XML o JSON", parent=self, action=Gtk.FileChooserAction.OPEN)
            dlg.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Importar", Gtk.ResponseType.OK)
            flt = Gtk.FileFilter()
            flt.set_name("XML / JSON")
            flt.add_pattern("*.xml")
            flt.add_pattern("*.json")
            dlg.add_filter(flt)
            if dlg.run() == Gtk.ResponseType.OK:
                try:
                    imp = _zbx().import_zabbix_file(dlg.get_filename())
                    targets.setdefault("cloud", []).extend(imp.get("cloud", []))
                    targets.setdefault("local_services", []).extend(imp.get("local_services", []))
                    targets.setdefault("servers", []).extend(imp.get("servers", []))
                    for rk, rv in imp.get("rules", {}).items():
                        self.controller.cfg.alerts.setdefault("rules", {}).setdefault(rk, {}).update(rv)
                    self.controller.cfg.save_targets()
                    self.controller.cfg.save_alerts()
                    self.controller.alert_engine.update_cfg(self.controller.cfg.alerts)
                    s = imp.get("summary", {})
                    status_lbl.set_text(f"Importado: {s.get('websites', 0)} webs, {s.get('services', 0)} svcs, {s.get('servers', 0)} srvs")
                    refresh_table()
                except Exception as exc:
                    status_lbl.set_text(f"Error: {str(exc)[:40]}")
            dlg.destroy()

        def on_export(_b):
            dlg = Gtk.FileChooserDialog(title="Exportar XML o JSON", parent=self, action=Gtk.FileChooserAction.SAVE)
            dlg.add_buttons("Cancelar", Gtk.ResponseType.CANCEL, "Guardar", Gtk.ResponseType.OK)
            dlg.set_current_name("sihiza_hud_export.xml")
            if dlg.run() == Gtk.ResponseType.OK:
                path = dlg.get_filename()
                try:
                    if path.lower().endswith(".json"):
                        import json as _json
                        with open(path, "w", encoding="utf-8") as f:
                            _json.dump(_zbx().export_zabbix_json(targets, self.controller.cfg.alerts), f, indent=2, ensure_ascii=False)
                    else:
                        with open(path, "w", encoding="utf-8") as f:
                            f.write(_zbx().export_zabbix_xml(targets, self.controller.cfg.alerts))
                    status_lbl.set_text(f"Exportado: {os.path.basename(path)}")
                except Exception as exc:
                    status_lbl.set_text(f"Error: {str(exc)[:40]}")
            dlg.destroy()

        cat_combo.connect("changed", refresh_table)
        tree.get_selection().connect("changed", update_detail_panel)
        tree.connect("row-activated", lambda *_a: open_edit_dialog())
        btn_edit_host.connect("clicked", open_edit_dialog)
        btn_test_sel.connect("clicked", on_test_sel)
        btn_del_sel.connect("clicked", on_del_sel)
        btn_add_host.connect("clicked", open_add_host_dialog)
        btn_cats.connect("clicked", open_categories_dialog)
        btn_import.connect("clicked", on_import)
        btn_export.connect("clicked", on_export)
        refresh_table()
        update_detail_panel()

        info_lbl = Gtk.Label(label=f"{t('about_paths')}: {self.controller.cfg.targets_path}", xalign=0)
        info_lbl.set_selectable(True)
        outer.pack_end(info_lbl, False, False, 2)
        return outer

    def _build_alerts_tab(self) -> Gtk.Widget:
        sc = Gtk.ScrolledWindow()
        sc.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        sc.add(box)
        t = self.controller.t
        al = self.controller.cfg.alerts
        rules = al.setdefault("rules", {})
        sounds_cfg = al.setdefault("sounds", {})

        notif_chk = Gtk.CheckButton(label=t("alerts_enable"))
        notif_chk.set_active(bool(al.get("notifications_enabled", True)))
        notif_chk.connect("toggled", lambda c: self._save_alert("notifications_enabled", c.get_active()))
        box.pack_start(notif_chk, False, False, 0)

        sound_chk = Gtk.CheckButton(label=t("alerts_sound"))
        sound_chk.set_active(bool(al.get("sound_enabled", True)))
        sound_chk.connect("toggled", lambda c: self._save_alert("sound_enabled", c.get_active()))
        box.pack_start(sound_chk, False, False, 0)

        test_hb = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        test_sev_cb = Gtk.ComboBoxText()
        test_sev_cb.append("warning", "⚠ Advertencia (Warning)")
        test_sev_cb.append("high", "🟠 Alto (High)")
        test_sev_cb.append("disaster", "🔴 Crítico (Disaster)")
        test_sev_cb.append("ok", "🟢 Resuelto (OK)")
        test_sev_cb.append("all", "🎨 Probar los 4 niveles")
        test_sev_cb.set_active_id("warning")
        btn_test_notif = Gtk.Button(label="🔔 Probar notificación")

        def on_test_notif(_b):
            sel = test_sev_cb.get_active_id() or "warning"
            demos = (
                [
                    ("ok", "low", "OK — Prueba Sihiza HUD", "Servicio recuperado correctamente"),
                    ("warning", "normal", "[ADVERTENCIA] Prueba Sihiza HUD", "Latencia o uso elevado (ejemplo)"),
                    ("high", "normal", "[ALTO] Prueba Sihiza HUD", "DNS del equipo o umbral alto (ejemplo)"),
                    ("disaster", "critical", "[CRÍTICO] Prueba Sihiza HUD", "Servicio caído o fallo crítico (ejemplo)"),
                ]
                if sel == "all"
                else [
                    {
                        "ok": ("ok", "low", "OK — Prueba Sihiza HUD", "Servicio recuperado correctamente"),
                        "warning": ("warning", "normal", "[ADVERTENCIA] Prueba Sihiza HUD", "Latencia o umbral preventivo (ejemplo)"),
                        "high": ("high", "normal", "[ALTO] Prueba Sihiza HUD", "Alerta de severidad alta (ejemplo)"),
                        "disaster": ("disaster", "critical", "[CRÍTICO] Prueba Sihiza HUD", "Alerta crítica de ejemplo"),
                    }[sel]
                ]
            )
            for sev, urg, title_n, body_n in demos:
                self.controller.alert_engine._send_notification(title_n, body_n, urgency=urg, severity=sev)
            if bool(al.get("sound_enabled", True)):
                snd_key = "resolved" if demos[-1][0] == "ok" else demos[-1][0]
                play_sound(sounds_cfg.get(snd_key, "02_soft_marimba.wav"))

        btn_test_notif.connect("clicked", on_test_notif)
        test_hb.pack_start(test_sev_cb, False, False, 0)
        test_hb.pack_start(btn_test_notif, False, False, 0)
        box.pack_start(test_hb, False, False, 0)

        # Per-severity sound selectors (10 sounds)
        snd_frame = Gtk.Frame(label="Sonidos por criticidad")
        snd_grid = Gtk.Grid(column_spacing=8, row_spacing=6)
        snd_grid.set_border_width(8)
        sev_defs = [
            ("warning", t("sev_warning", "Alto / Warning"), "02_soft_marimba.wav"),
            ("high", t("sev_high", "Peligro / High"), "05_normal_chime.wav"),
            ("disaster", t("sev_disaster", "Crítico / Disaster"), "09_critical_klaxon.wav"),
            ("resolved", "Resuelto / OK", "03_soft_resolved.wav"),
        ]
        for r_i, (sev_key, sev_label, default_wav) in enumerate(sev_defs):
            snd_grid.attach(Gtk.Label(label=sev_label, xalign=0), 0, r_i, 1, 1)
            combo = Gtk.ComboBoxText()
            for fname, flabel in SOUND_CATALOG:
                combo.append(fname, flabel)
            combo.set_active_id(sounds_cfg.get(sev_key, default_wav))

            def on_snd_changed(cb, sk=sev_key):
                val = cb.get_active_id()
                if val:
                    sounds_cfg[sk] = val
                    self.controller.cfg.save_alerts()
                    self.controller.alert_engine.update_cfg(self.controller.cfg.alerts)

            combo.connect("changed", on_snd_changed)
            combo.set_hexpand(True)
            snd_grid.attach(combo, 1, r_i, 1, 1)

            test_b = Gtk.Button(label="▶")
            test_b.set_tooltip_text(t("btn_test"))
            test_b.connect("clicked", lambda _b, cb=combo: AlertEngine.play_sound(cb.get_active_id() or "02_soft_marimba.wav"))
            snd_grid.attach(test_b, 2, r_i, 1, 1)

        snd_frame.add(snd_grid)
        box.pack_start(snd_frame, False, False, 0)

        # Severity filters for Notifications, Sound, Tray & Resolved
        flt_frame = Gtk.Frame(label="Filtros por criticidad (qué mostrar y dónde)")
        flt_grid = Gtk.Grid(column_spacing=10, row_spacing=6)
        flt_grid.set_border_width(8)
        sev_opts = [
            ("warning", "Desde Alto (Todas)"),
            ("high", "Desde Peligro (Peligro + Crítico)"),
            ("disaster", "Solo Crítico"),
            ("none", "Desactivado"),
        ]
        for r_i, (fkey, flbl) in enumerate([
            ("notify_min_severity", "Notificación de escritorio:"),
            ("sound_min_severity", "Reproducir sonido:"),
            ("tray_min_severity", "Mostrar en Tray:"),
        ]):
            flt_grid.attach(Gtk.Label(label=flbl, xalign=0), 0, r_i, 1, 1)
            fcb = Gtk.ComboBoxText()
            for ov, ol in sev_opts:
                fcb.append(ov, ol)
            fcb.set_active_id(al.get(fkey, "warning"))
            fcb.connect("changed", lambda cb, k=fkey: self._save_alert(k, cb.get_active_id() or "warning"))
            fcb.set_hexpand(True)
            flt_grid.attach(fcb, 1, r_i, 1, 1)

        res_chk = Gtk.CheckButton(label="Notificar cuando una alerta se resuelve (OK)")
        res_chk.set_active(bool(al.get("notify_resolved", True)))
        res_chk.connect("toggled", lambda c: self._save_alert("notify_resolved", c.get_active()))
        flt_grid.attach(res_chk, 0, 3, 2, 1)
        flt_frame.add(flt_grid)
        box.pack_start(flt_frame, False, False, 0)

        grid = Gtk.Grid(column_spacing=12, row_spacing=8)
        cd_spin = Gtk.SpinButton.new_with_range(10, 3600, 10)
        cd_spin.set_value(int(al.get("cooldown_sec", 300)))
        cd_spin.connect("value-changed", lambda s: self._save_alert("cooldown_sec", int(s.get_value())))
        grid.attach(Gtk.Label(label=t("alerts_cooldown"), xalign=0), 0, 0, 1, 1)
        grid.attach(cd_spin, 1, 0, 1, 1)

        cf_spin = Gtk.SpinButton.new_with_range(1, 5, 1)
        cf_spin.set_value(int(al.get("confirm_samples", 2)))
        cf_spin.connect("value-changed", lambda s: self._save_alert("confirm_samples", int(s.get_value())))
        grid.attach(Gtk.Label(label="Confirmaciones (anti-falsas alarmas):", xalign=0), 0, 1, 1, 1)
        grid.attach(cf_spin, 1, 1, 1, 1)

        row_idx = 2
        for rule_key, label in [
            ("cpu_pct", "CPU (%)"),
            ("ram_pct", "RAM (%)"),
            ("disk_pct", "Disk (%)"),
            ("ssl_days", "SSL (days <)"),
            ("latency_ms", "HTTP Latency (ms)"),
        ]:
            r = rules.setdefault(rule_key, {"enabled": True, "warning": 75, "high": 88, "disaster": 96})
            grid.attach(Gtk.Label(label=label, xalign=0), 0, row_idx, 1, 1)
            hbox = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            for lvl in ("warning", "high", "disaster"):
                sp = Gtk.SpinButton.new_with_range(1, 10000, 1)
                sp.set_value(float(r.get(lvl, 80)))
                sp.set_tooltip_text(lvl)
                sp.connect(
                    "value-changed",
                    lambda s, rd=r, k=lvl: (
                        rd.__setitem__(k, float(s.get_value())),
                        self.controller.cfg.save_alerts(),
                        self.controller.alert_engine.update_cfg(self.controller.cfg.alerts),
                    ),
                )
                hbox.pack_start(sp, False, False, 0)
            grid.attach(hbox, 1, row_idx, 1, 1)
            row_idx += 1

        box.pack_start(grid, False, False, 0)
        return sc

    def _build_help_tab(self) -> Gtk.Widget:
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_border_width(12)
        t = self.controller.t

        head = Gtk.Label()
        head.set_markup(f"<b>{__app_name__}</b> — {t('about_version')} {__version__}")
        head.set_xalign(0.0)
        box.pack_start(head, False, False, 0)

        diag_frame = Gtk.Frame(label=t("about_deps"))
        diag_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        diag_box.set_border_width(8)
        for name, ok, detail in system_diagnostics():
            c = SEVERITY_COLORS["ok"] if ok else SEVERITY_COLORS["warning"]
            diag_box.pack_start(KVRow(name, f"{'OK' if ok else 'WARN'} ({detail})", c), False, False, 0)
        diag_frame.add(diag_box)
        box.pack_start(diag_frame, False, False, 0)

        cli_lbl = Gtk.Label(
            label=(
                "CLI:\n"
                "  sihiza-hud --version\n"
                "  sihiza-hud --check\n"
                "  sihiza-hud --mode unified|split\n"
                "  sihiza-hud --settings"
            ),
            xalign=0.0,
        )
        cli_lbl.set_selectable(True)
        box.pack_start(cli_lbl, False, False, 4)
        return box

    def _update_ui_key(self, key: str, value) -> None:
        self.controller.cfg.ui[key] = value
        self.controller.cfg.save_ui()

    def _save_alert(self, key: str, value) -> None:
        self.controller.cfg.alerts[key] = value
        self.controller.cfg.save_alerts()
        self.controller.alert_engine.update_cfg(self.controller.cfg.alerts)

    def _on_mode_changed(self, combo: Gtk.ComboBoxText) -> None:
        self._update_ui_key("mode", combo.get_active_id() or "unified")
        self.controller.rebuild_windows()

    def _on_free_move_toggled(self, chk: Gtk.CheckButton) -> None:
        self._update_ui_key("free_move", chk.get_active())
        self.controller.rebuild_windows()

    def _on_layer_toggled(self, chk: Gtk.CheckButton) -> None:
        top = chk.get_active()
        self._update_ui_key("always_on_top", top)
        for w in self.controller.windows.values():
            w.apply_layer(top)

    def _on_lang_changed(self, combo: Gtk.ComboBoxText) -> None:
        lang = combo.get_active_id() or "es"
        self._update_ui_key("lang", lang)
        self.controller.translator.set_lang(lang)
        self.controller.rebuild_windows()

    def _on_section_toggled(self, chk: Gtk.CheckButton, sec: str) -> None:
        cur = list(self.controller.cfg.ui.get("enabled_sections", SECTIONS_ORDER))
        if chk.get_active() and sec not in cur:
            cur.append(sec)
        elif not chk.get_active() and sec in cur:
            cur.remove(sec)
        ordered = [s for s in SECTIONS_ORDER if s in cur]
        self._update_ui_key("enabled_sections", ordered)
        self.controller.rebuild_windows()

    def _on_color_set(self, btn: Gtk.ColorButton) -> None:
        rgba = btn.get_rgba()
        hex_c = "#{:02x}{:02x}{:02x}".format(
            int(rgba.red * 255), int(rgba.green * 255), int(rgba.blue * 255)
        )
        self._update_ui_key("accent", hex_c)
        self.controller.apply_css()


class HudController:
    def __init__(
        self,
        cfg: ConfigStore,
        mode_override: str | None = None,
        open_settings_on_start: bool = False,
    ):
        self.cfg = cfg
        if mode_override in ("unified", "split"):
            self.cfg.ui["mode"] = mode_override

        self.translator = Translator(self.cfg.ui.get("lang", "es"))
        self.alert_engine = AlertEngine(self.cfg.alerts)
        self.windows: dict[str, HudWindow] = {}
        self.css_provider = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            Gdk.Screen.get_default(),
            self.css_provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

        self.visible = bool(self.cfg.ui.get("visible", True))
        self._prev_cpu = read_cpu_sample()
        self._prev_net = read_net_bytes()
        self._prev_ts = time.monotonic()
        self._aws_cache: dict = {}
        self._last_aws_check = 0.0
        self._cloud_data: dict = {}
        self._last_local_data: dict | None = None
        self._local_busy = False
        self._cloud_busy = False
        self._pool = ThreadPoolExecutor(max_workers=2)
        self._settings_dlg: SettingsDialog | None = None

        self.apply_css()
        self._setup_tray()
        self.rebuild_windows()

        self._local_timer_id: int | None = None
        self._cloud_timer_id: int | None = None
        self.reschedule_timers()
        self._trigger_local_refresh()
        self._trigger_cloud_refresh(force_aws=True)

        if open_settings_on_start:
            GLib.idle_add(self.open_settings)

    def reschedule_timers(self) -> None:
        if self._local_timer_id:
            GLib.source_remove(self._local_timer_id)
        if self._cloud_timer_id:
            GLib.source_remove(self._cloud_timer_id)
        local_ms = max(1000, int(self.cfg.ui.get("local_interval_sec", 3)) * 1000)
        cloud_ms = max(5000, int(self.cfg.ui.get("cloud_interval_sec", 30)) * 1000)
        self._local_timer_id = GLib.timeout_add(local_ms, self._tick_local)
        self._cloud_timer_id = GLib.timeout_add(cloud_ms, self._tick_cloud)

    def t(self, key: str, default: str | None = None) -> str:
        return self.translator.t(key, default)

    def apply_css(self) -> None:
        ui = self.cfg.ui
        accent = ui.get("accent", "#58a6ff")
        opacity = float(ui.get("opacity", 0.94))
        bg = _rgba_css(ui.get("bg_color", "#0d1117"), opacity)
        card_bg = _rgba_css(ui.get("card_color", "#161b22"), min(1.0, opacity + 0.03))
        border = _rgba_css(accent, 0.38)
        fs = int(ui.get("font_size", 11))
        rad = int(ui.get("border_radius", 12))
        compact = bool(ui.get("compact", False))
        pad_outer = 6 if compact else 10
        pad_card = 5 if compact else 8
        css = f"""
        window.hud-window {{ background-color: transparent; }}
        .hud-container {{
            background-color: {bg};
            border: 1px solid {border};
            border-radius: {rad}px;
            padding: {pad_outer}px;
            color: #e6edf3;
        }}
        .hud-header {{ padding: 2px 4px; }}
        .hud-title {{ font-weight: 700; font-size: {fs + 2}px; color: {accent}; }}
        .hud-card {{
            background-color: {card_bg};
            border: 1px solid rgba(255,255,255,0.07);
            border-radius: {max(0, rad - 4)}px;
            padding: {pad_card}px;
        }}
        .card-title {{ font-weight: 700; font-size: {fs}px; color: {accent}; }}
        .card-badge {{ font-size: {max(9, fs - 1)}px; color: #8b949e; }}
        .kv-key {{ font-size: {fs}px; color: #8b949e; }}
        .kv-val {{ font-size: {fs}px; font-weight: 600; }}
        .muted {{ color: #8b949e; font-size: {fs}px; }}
        .icon-btn {{ padding: 1px 5px; min-height: 20px; min-width: 20px; color: #8b949e; }}
        .icon-btn:hover {{ color: {accent}; }}
        .ep-btn, .link-btn {{ padding: 2px 4px; min-height: 20px; }}
        .ep-details {{ padding-left: 8px; }}
        """
        self.css_provider.load_from_data(css.encode("utf-8"))

    def _setup_tray(self) -> None:
        if not HAS_INDICATOR:
            self.indicator = None
            return
        icon_name, theme_dir = _find_icon_name_or_path(tray=True)
        self.indicator = AyatanaAppIndicator3.Indicator.new(
            "sihiza-hud",
            icon_name,
            AyatanaAppIndicator3.IndicatorCategory.APPLICATION_STATUS,
        )
        if theme_dir:
            self.indicator.set_icon_theme_path(theme_dir)
            svg_file = os.path.join(theme_dir, f"{icon_name}.svg")
            if os.path.isfile(svg_file):
                self.indicator.set_icon_full(svg_file, "Sihiza HUD")
        self.indicator.set_title(__app_name__)
        self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)
        self._build_tray_menu()

    def _build_tray_menu(self, alerts: list[AlertItem] | None = None) -> None:
        if not self.indicator:
            return
        from .alerts import SEVERITY_ORDER

        menu = Gtk.Menu()
        al_cfg = self.cfg.alerts
        t_min_key = al_cfg.get("tray_min_severity", "warning")
        t_min = 99 if t_min_key == "none" else SEVERITY_ORDER.get(t_min_key, 1)
        filtered = [a for a in (alerts or []) if SEVERITY_ORDER.get(a.severity, 1) >= t_min]

        # Alerts submenu in Tray
        if t_min < 99:
            al_mi = Gtk.MenuItem(label=f"🚨 {self.t('tray_alerts')} ({len(filtered)})")
            sub = Gtk.Menu()
            if not filtered:
                sub.append(Gtk.MenuItem(label=self.t("lbl_no_alerts")))
            else:
                for a in filtered[:10]:
                    sev_lbl = self.t(f"sev_{a.severity}", a.severity.upper())
                    item_mi = Gtk.MenuItem(label=f"[{sev_lbl}] {a.source}: {a.message}" + (" ✓" if a.acked else ""))
                    item_mi.connect("activate", lambda _m, k=a.key: self.alert_engine.ack(k))
                    sub.append(item_mi)
            al_mi.set_submenu(sub)
            menu.append(al_mi)

        muted = time.time() < float(al_cfg.get("mute_until", 0.0))
        snooze_lbl = "🔔 Reactivar alertas" if muted else "🔕 Silenciar alertas (30 min)"

        def toggle_snooze(_m):
            self.cfg.alerts["mute_until"] = 0.0 if muted else (time.time() + 1800)
            self.cfg.save_alerts()
            self.alert_engine.update_cfg(self.cfg.alerts)
            self._build_tray_menu(list(self.alert_engine.active.values()))

        items = [
            (snooze_lbl, toggle_snooze),
            (self.t("tray_show_hide"), lambda *_: self.set_visible(not self.visible)),
            (
                self.t("tray_mode_split")
                if self.cfg.ui.get("mode", "unified") == "unified"
                else self.t("tray_mode_unified"),
                lambda *_: self.toggle_mode(),
            ),
            (self.t("tray_refresh"), lambda *_: self._trigger_cloud_refresh(force_aws=True)),
            (self.t("tray_settings"), lambda *_: self.open_settings()),
            (self.t("tray_quit"), lambda *_: self.quit()),
        ]
        for label, cb in items:
            mi = Gtk.MenuItem(label=label)
            mi.connect("activate", cb)
            menu.append(mi)
        menu.show_all()
        self.indicator.set_menu(menu)

        if any(a.severity in ("high", "disaster") and not a.acked for a in filtered):
            self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ATTENTION)
        else:
            self.indicator.set_status(AyatanaAppIndicator3.IndicatorStatus.ACTIVE)

    def rebuild_windows(self) -> None:
        for w in list(self.windows.values()):
            w.destroy()
        self.windows.clear()

        enabled_set = set(self.cfg.ui.get("enabled_sections", SECTIONS_ORDER))
        enabled = [s for s in SECTIONS_ORDER if s in enabled_set] or ["local"]

        if self.cfg.ui.get("mode", "unified") == "unified":
            self.windows["unified"] = HudWindow(
                self, "unified", f"{__app_name__} v{__version__}", enabled
            )
        else:
            for sec in enabled:
                title = self.t(f"sec_{sec}", sec.upper())
                self.windows[sec] = HudWindow(self, sec, title, [sec])

        hidden = set(self.cfg.ui.get("hidden_windows", []))
        for k, w in self.windows.items():
            if self.visible and k not in hidden:
                w.show_all()
            else:
                w.hide()
        if self._last_local_data:
            self._apply_local_result(self._last_local_data)
        if self._cloud_data:
            self._apply_cloud_result(self._cloud_data)
        self._build_tray_menu()

    def reapply_geometries(self) -> None:
        for w in self.windows.values():
            w.apply_geometry()

    def hide_window(self, window_key: str) -> None:
        if window_key == "unified" or len(self.windows) <= 1:
            self.set_visible(False)
            return
        w = self.windows.get(window_key)
        if w:
            w.hide()
        hidden = set(self.cfg.ui.get("hidden_windows", []))
        hidden.add(window_key)
        self.cfg.ui["hidden_windows"] = sorted(hidden)
        if all(not win.get_visible() for win in self.windows.values()):
            self.visible = False
            self.cfg.ui["visible"] = False
        self.cfg.save_ui()

    def set_visible(self, visible: bool) -> None:
        self.visible = visible
        self.cfg.ui["visible"] = visible
        if visible:
            self.cfg.ui["hidden_windows"] = []
        self.cfg.save_ui()
        for w in self.windows.values():
            if visible:
                w.show_all()
            else:
                w.hide()

    def toggle_mode(self) -> None:
        cur = self.cfg.ui.get("mode", "unified")
        self.cfg.ui["mode"] = "split" if cur == "unified" else "unified"
        self.cfg.save_ui()
        self.rebuild_windows()

    def toggle_layer(self) -> None:
        nxt = not bool(self.cfg.ui.get("always_on_top", False))
        self.cfg.ui["always_on_top"] = nxt
        self.cfg.save_ui()
        for w in self.windows.values():
            w.apply_layer(nxt)

    def open_settings(self) -> None:
        if self._settings_dlg and self._settings_dlg.get_visible():
            self._settings_dlg.present()
            return
        self._settings_dlg = SettingsDialog(self)
        self._settings_dlg.present()

    def _get_section_box(self, sec: str) -> tuple[Gtk.Box | None, Gtk.Label | None]:
        for w in self.windows.values():
            if sec in w.section_containers:
                return w.section_containers[sec], w.section_badges.get(sec)
        return None, None

    def _sync_kv_box(self, box: Gtk.Box, specs: list[tuple[str, str, str]]) -> None:
        children = box.get_children()
        if len(children) == len(specs) and all(
            isinstance(c, KVRow) and c.key_lbl.get_text() == k
            for c, (k, _v, _a) in zip(children, specs)
        ):
            for c, (_k, v, acc) in zip(children, specs):
                c.set_value(v, acc)
            return
        self._replace_box(box, [KVRow(k, v, acc) for k, v, acc in specs])

    def _replace_box(self, box: Gtk.Box, widgets: list[Gtk.Widget]) -> None:
        for child in list(box.get_children()):
            box.remove(child)
        for wg in widgets:
            box.pack_start(wg, False, False, 0)
        box.show_all()

    def _tick_local(self) -> bool:
        self._trigger_local_refresh()
        return True

    def _trigger_local_refresh(self) -> None:
        if self._local_busy:
            return
        self._local_busy = True

        def work():
            try:
                now = time.monotonic()
                dt = max(0.2, now - self._prev_ts)
                cur_cpu = read_cpu_sample()
                cur_net = read_net_bytes()

                cpu_pct = 0.0
                if cur_cpu and self._prev_cpu:
                    d_idle = cur_cpu[0] - self._prev_cpu[0]
                    d_tot = cur_cpu[1] - self._prev_cpu[1]
                    if d_tot > 0:
                        cpu_pct = max(0.0, min(100.0, 100.0 * (1.0 - d_idle / d_tot)))

                rx_bps = max(0.0, (cur_net[0] - self._prev_net[0]) / dt)
                tx_bps = max(0.0, (cur_net[1] - self._prev_net[1]) / dt)
                self._prev_cpu, self._prev_net, self._prev_ts = cur_cpu, cur_net, now

                mem_used, _mem_avail, mem_tot, mem_pct = read_mem()
                temp_c = read_cpu_temp()
                gpu_info = read_gpu_info()
                ip_str = get_local_ip()

                disks = []
                disk_pcts: list[tuple[str, float]] = []
                for d in self.cfg.targets.get("local_disks", []):
                    if not d.get("enabled", True):
                        continue
                    info = disk_summary(d.get("path", "/"))
                    if info:
                        pct, free_gb, _tot = info
                        label = d.get("label") or d.get("name") or d.get("path", "/")
                        disk_pcts.append((label, pct))
                        disks.append((label, pct, free_gb))

                rclone = self.cfg.targets.get("rclone_service") or {}
                rclone_info = None
                if rclone.get("enabled") and rclone.get("service"):
                    active = check_service_active(rclone["service"], user=True)
                    mounted = bool(rclone.get("mount_path") and os.path.ismount(rclone["mount_path"]))
                    rclone_info = (rclone.get("service", "OneDrive"), active, mounted)

                ss_tick = getattr(self, "_ss_tick", 0)
                self._ss_tick = ss_tick + 1
                ss_every = max(1, int(self.cfg.ui.get("ss_every_n_ticks", 2)))
                pause_ss = bool(self.cfg.ui.get("pause_ss_when_hidden", True))
                should_ss = (self.visible or not pause_ss) and (ss_tick % ss_every == 0)
                if should_ss or not hasattr(self, "_last_ss_info"):
                    self._last_ss_info = inspect_network_ss()
                ss_info = self._last_ss_info
                snapshot = {
                    "local": {"cpu_pct": cpu_pct, "ram_pct": mem_pct, "disk_pcts": disk_pcts},
                    "cloud": self._cloud_data,
                }
                alerts = self.alert_engine.evaluate(snapshot, self.translator)

                payload = {
                    "cpu_pct": cpu_pct,
                    "temp_c": temp_c,
                    "mem_used": mem_used,
                    "mem_tot": mem_tot,
                    "mem_pct": mem_pct,
                    "rx_bps": rx_bps,
                    "tx_bps": tx_bps,
                    "ip_str": ip_str,
                    "gpu": gpu_info,
                    "disks": disks,
                    "rclone_info": rclone_info,
                    "ss_info": ss_info,
                    "alerts": alerts,
                }
                GLib.idle_add(self._apply_local_result, payload)
            finally:
                self._local_busy = False

        self._pool.submit(work)

    def _apply_local_result(self, data: dict) -> bool:
        self._last_local_data = data
        if not self.visible:
            self._render_alerts(data["alerts"])
            return False
        cpu_pct = data["cpu_pct"]
        temp_c = data["temp_c"]
        mem_used = data["mem_used"]
        mem_tot = data["mem_tot"]
        mem_pct = data["mem_pct"]
        rx_bps = data["rx_bps"]
        tx_bps = data["tx_bps"]
        ip_str = data["ip_str"]
        gpu = data["gpu"]

        local_box, local_badge = self._get_section_box("local")
        if local_box:
            specs: list[tuple[str, str, str]] = [
                (self.t("lbl_cpu"), f"{cpu_pct:.1f}% ({temp_c:.0f}°C)" if temp_c else f"{cpu_pct:.1f}%", "#e6edf3"),
                (self.t("lbl_ram"), f"{mem_pct:.0f}% ({mem_used:.1f}/{mem_tot:.1f} GB)", "#e6edf3"),
                (self.t("lbl_traffic"), f"↓ {fmt_rate(rx_bps)}  ↑ {fmt_rate(tx_bps)}", "#e6edf3"),
                ("IP", ip_str, "#e6edf3"),
            ]
            if gpu:
                specs.append((self.t("lbl_gpu"), gpu.get("text", "GPU"), "#e6edf3"))

            conn = (self._cloud_data or {}).get("connectivity") or {}
            if conn.get("enabled"):
                lk = conn.get("link") or {}
                ltype = lk.get("type")
                if not conn.get("link_ok", True):
                    specs.append(("ISP / Red", "Sin enlace", SEVERITY_COLORS["high"]))
                elif not conn.get("gateway_ok", True):
                    specs.append(("ISP / Red", "Sin Router", SEVERITY_COLORS["high"]))
                elif not conn.get("internet_ok", True):
                    specs.append(("ISP / Red", "Sin Internet", SEVERITY_COLORS["high"]))
                elif not conn.get("system_dns_ok", True) and conn.get("backup_ok", False):
                    specs.append(("ISP / Red", "DNS equipo caído", SEVERITY_COLORS["high"]))
                elif not conn.get("dns_ok", True):
                    specs.append(("ISP / Red", "Fallo DNS", SEVERITY_COLORS["high"]))
                else:
                    wf = conn.get("wifi")
                    if ltype == "ethernet":
                        sp = f" {lk['speed_mbps']}M" if lk.get("speed_mbps") else ""
                        link_txt = f" · Cable{sp}"
                    elif wf:
                        link_txt = f" · Wi-Fi {wf['dbm']:.0f}dBm"
                    else:
                        link_txt = ""
                    specs.append(("ISP / Red", f"Online ({conn.get('isp_ms', '?')}ms){link_txt}", SEVERITY_COLORS["ok"]))

            for label, pct, free_gb in data["disks"]:
                specs.append((label, f"{pct:.0f}% ({free_gb:.0f}G {self.t('lbl_free')})", "#e6edf3"))

            if data["rclone_info"]:
                svc_name, active, mounted = data["rclone_info"]
                val = "ON (mounted)" if (active and mounted) else ("ON" if active else "OFF")
                specs.append((svc_name, val, SEVERITY_COLORS["ok"] if active else SEVERITY_COLORS["warning"]))

            self._sync_kv_box(local_box, specs)
            if local_badge:
                local_badge.set_text(f"CPU {cpu_pct:.0f}%")

        sec_box, sec_badge = self._get_section_box("security")
        if sec_box:
            total_est, app_counts, _app_dests, p_loc, p_exp = data["ss_info"]
            sec_specs: list[tuple[str, str, str]] = [
                (self.t("lbl_conns_active"), str(total_est), "#e6edf3"),
                (self.t("lbl_ports") + " (local)", ", ".join(p_loc[:6]) or "-", "#e6edf3"),
                (self.t("lbl_ports") + " (exposed)", ", ".join(p_exp[:6]) or "-", "#e6edf3"),
            ]
            for proc, cnt in app_counts[:4]:
                sec_specs.append((f"  {proc}", str(cnt), "#e6edf3"))
            self._sync_kv_box(sec_box, sec_specs)
            if sec_badge:
                sec_badge.set_text(f"{len(p_loc) + len(p_exp)} ports")

        self._render_alerts(data["alerts"])
        return False

    def _render_alerts(self, alerts: list[AlertItem]) -> None:
        sig = tuple((a.key, a.severity, a.acked) for a in alerts)
        if getattr(self, "_last_alert_sig", None) != sig:
            self._last_alert_sig = sig
            self._build_tray_menu(alerts)

        if not self.visible:
            return
        al_box, al_badge = self._get_section_box("alerts")
        if not al_box:
            return
        if al_badge:
            al_badge.set_text(str(len(alerts)))
        if not alerts:
            self._replace_box(
                al_box,
                [KVRow("Status", self.t("lbl_no_alerts"), SEVERITY_COLORS["ok"])],
            )
            return

        widgets: list[Gtk.Widget] = []
        for item in alerts[:8]:
            row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
            color = SEVERITY_COLORS.get(item.severity, "#e6edf3")
            sev_lbl = self.t(f"sev_{item.severity}", item.severity.upper())
            lbl = Gtk.Label()
            lbl.set_xalign(0.0)
            lbl.set_ellipsize(Pango.EllipsizeMode.END)
            esc_msg = GLib.markup_escape_text(f"{item.source}: {item.message}")
            lbl.set_markup(f'<span foreground="{color}">● [{sev_lbl}]</span> {esc_msg}')
            row.pack_start(lbl, True, True, 0)
            if not item.acked:
                ack_btn = Gtk.Button(label=self.t("btn_ack"))
                ack_btn.set_relief(Gtk.ReliefStyle.NONE)
                ack_btn.connect("clicked", lambda _b, k=item.key: self.alert_engine.ack(k))
                row.pack_end(ack_btn, False, False, 0)
            widgets.append(row)
        self._replace_box(al_box, widgets)

    def _tick_cloud(self) -> bool:
        self._trigger_cloud_refresh(force_aws=False)
        return True

    def _trigger_cloud_refresh(self, force_aws: bool) -> None:
        if self._cloud_busy:
            return
        self._cloud_busy = True

        def work():
            try:
                res = collect_cloud_concurrent(
                    self.cfg.targets,
                    self._aws_cache,
                    force_aws=force_aws,
                    last_aws_check=self._last_aws_check,
                    aws_interval_sec=int(self.cfg.ui.get("aws_interval_sec", 120)),
                )
                self._aws_cache = res.get("aws", {})
                self._last_aws_check = res.get("last_aws_check", self._last_aws_check)
                GLib.idle_add(self._apply_cloud_result, res)
            finally:
                self._cloud_busy = False

        self._pool.submit(work)

    def _apply_cloud_result(self, res: dict) -> bool:
        self._cloud_data = res
        if not self.visible:
            return False

        aws_box, aws_badge = self._get_section_box("aws")
        if aws_box:
            aws = res.get("aws") or {}
            extra_srvs = res.get("servers") or []
            widgets: list[Gtk.Widget] = []
            if self.cfg.targets.get("aws", {}).get("enabled", False):
                if aws.get("auth_ok"):
                    inst = aws.get("inst", ("-", "-"))
                    widgets.extend([
                        KVRow(self.t("lbl_instance"), f"{inst[0]} ({inst[1]})"),
                        KVRow(self.t("lbl_backup"), str(aws.get("snap", "-"))),
                    ])
                    cpu = aws.get("cpu")
                    if cpu and len(cpu) >= 2:
                        widgets.append(KVRow("CPU", f"avg {cpu[0]:.1f}% · max {cpu[1]:.1f}%"))
                    vps = aws.get("vps") or {}
                    if vps:
                        widgets.append(KVRow("RAM", f"{vps.get('mem_used', 0)}/{vps.get('mem_tot', 0)} MB"))
                        widgets.append(KVRow("Disk", f"{vps.get('df_used', '?')}/{vps.get('df_tot', '?')}G ({vps.get('df_pct', '?')})"))
                        for cname, healthy, cst in vps.get("containers", [])[:6]:
                            c = SEVERITY_COLORS["ok"] if healthy else SEVERITY_COLORS["disaster"]
                            widgets.append(KVRow(f"  {cname}", cst[:24], c))
                else:
                    msg = aws.get("error") or ("Consultando AWS..." if not aws else self.t("lbl_aws_expired"))
                    widgets.append(KVRow("AWS", msg, SEVERITY_COLORS["warning"]))

            for srv in extra_srvs:
                sname = srv.get("name", "Server")
                prov = srv.get("provider", "ssh")
                if srv.get("ok"):
                    svps = srv.get("vps") or {}
                    summary = f"{svps.get('mem_used', '?')}/{svps.get('mem_tot', '?')}M · {svps.get('df_pct', '?')}"
                    widgets.append(KVRow(f"{sname} ({prov})", summary, SEVERITY_COLORS["ok"]))
                else:
                    widgets.append(KVRow(f"{sname} ({prov})", "OFF", SEVERITY_COLORS["warning"]))

            self._replace_box(aws_box, widgets or [KVRow("Cloud / SSH", "Disabled")])
            if aws_badge:
                online = bool(aws.get("auth_ok")) or any(s.get("ok") for s in extra_srvs)
                aws_badge.set_text("ONLINE" if online else "OFF")

        web_box, web_badge = self._get_section_box("web")
        if web_box:
            widgets = []
            for _k, title, badge, ok, details, _meta in res.get("web_items", []):
                widgets.append(ExpandableEndpoint(title, badge, bool(ok), details, url=f"https://{title}"))
            self._replace_box(web_box, widgets or [KVRow("Webs", "-")])
            if web_badge:
                web_badge.set_text(f"{res.get('web_ok', 0)}/{res.get('web_tot', 0)}")

        hl_box, hl_badge = self._get_section_box("health")
        if hl_box:
            widgets = []
            for _k, title, badge, ok, details, _meta in res.get("health_items", []):
                widgets.append(ExpandableEndpoint(title, badge, bool(ok), details))
            self._replace_box(hl_box, widgets or [KVRow("Endpoints", "-")])
            if hl_badge:
                hl_badge.set_text(f"{res.get('hl_ok', 0)}/{res.get('hl_tot', 0)}")

        return False

    def quit(self) -> None:
        self._pool.shutdown(wait=False)
        Gtk.main_quit()
