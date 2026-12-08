import os
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

SEVERITY_ORDER = {"ok": 0, "warning": 1, "high": 2, "disaster": 3}
SEVERITY_COLORS = {
    "ok": "#6ec987",
    "warning": "#d4b86a",
    "high": "#d99b66",
    "disaster": "#d67b7b",
}

SOUND_CATALOG: list[tuple[str, str]] = [
    ("01_soft_drop.wav", "01 · Soft Drop (Suave)"),
    ("02_soft_marimba.wav", "02 · Soft Marimba (Suave)"),
    ("03_soft_resolved.wav", "03 · Soft Resolved (Suave)"),
    ("04_normal_ping.wav", "04 · Normal Ping (Normal)"),
    ("05_normal_chime.wav", "05 · Normal Chime (Normal)"),
    ("06_normal_sonar.wav", "06 · Normal Sonar (Normal)"),
    ("07_alert_double_beep.wav", "07 · Double Beep (Alerta)"),
    ("08_alert_triple_pulse.wav", "08 · Triple Pulse (Alerta)"),
    ("09_critical_klaxon.wav", "09 · Critical Klaxon (Crítico)"),
    ("10_critical_alarm.wav", "10 · Critical Alarm (Crítico)"),
]


@dataclass
class AlertItem:
    key: str
    severity: str  # warning | high | disaster
    source: str
    message: str
    since: float
    acked: bool = False


class AlertEngine:
    """Motor de alertas configurable con histéresis, cooldown anti-spam y sonido suave."""

    def __init__(self, alerts_cfg: dict):
        self.cfg = alerts_cfg
        self.active: dict[str, AlertItem] = {}
        self.last_notified: dict[str, float] = {}
        self.acked_keys: set[str] = set()
        self._fail_streaks: dict[str, int] = {}
        self._last_cloud_ts: float | None = None

    def update_cfg(self, alerts_cfg: dict):
        self.cfg = alerts_cfg

    def ack(self, key: str):
        self.acked_keys.add(key)
        if key in self.active:
            self.active[key].acked = True

    def clear_ack(self, key: str):
        self.acked_keys.discard(key)

    def _eval_threshold(self, rule_name: str, value: float, override: dict | None = None) -> str:
        rule = {**self.cfg.get("rules", {}).get(rule_name, {}), **(override or {})}
        if not rule.get("enabled", True):
            return "ok"
        op = rule.get("op", "ge")
        d = float(rule.get("disaster", 95))
        h = float(rule.get("high", 85))
        w = float(rule.get("warning", 75))
        if op == "lt":
            if value <= d:
                return "disaster"
            if value <= h:
                return "high"
            if value <= w:
                return "warning"
            return "ok"
        if value >= d:
            return "disaster"
        if value >= h:
            return "high"
        if value >= w:
            return "warning"
        return "ok"

    def evaluate(self, snapshot: dict, translator) -> list[AlertItem]:
        now = time.time()
        next_states: dict[str, tuple[str, str, str]] = {}
        rules = self.cfg.get("rules", {})

        # Local CPU & RAM
        local = snapshot.get("local", {})
        if "cpu_pct" in local:
            sev = self._eval_threshold("cpu_pct", local["cpu_pct"])
            if sev != "ok":
                next_states["local:cpu"] = (sev, "PC Local", f"CPU {local['cpu_pct']:.0f}%")
        if "ram_pct" in local:
            sev = self._eval_threshold("ram_pct", local["ram_pct"])
            if sev != "ok":
                next_states["local:ram"] = (sev, "PC Local", f"RAM {local['ram_pct']:.0f}%")
        for d_name, d_pct in local.get("disk_pcts", []):
            sev = self._eval_threshold("disk_pct", d_pct)
            if sev != "ok":
                next_states[f"local:disk:{d_name}"] = (sev, d_name, f"Disco {d_pct:.0f}%")

        # Connectivity / Link / Wi-Fi / ISP / DNS Root-Cause Decision Tree
        cloud = snapshot.get("cloud", {})
        conn = cloud.get("connectivity") or {}
        external_blocked = False
        isp_slow = False
        if conn.get("enabled"):
            link = conn.get("link") or {}
            link_type = link.get("type")
            link_ok = conn.get("link_ok", True)
            wifi = conn.get("wifi")
            if wifi and link_type in (None, "wifi"):
                wsev = self._eval_threshold("wifi_signal", float(wifi["dbm"]))
                if wsev != "ok":
                    next_states["net:wifi"] = (wsev, f"Wi-Fi ({wifi['iface']})", f"Señal baja {wifi['dbm']:.0f} dBm ({wifi['pct']}%)")
            if not link_ok:
                external_blocked = True
                lmsg = (
                    f"Cable desconectado ({link.get('iface')})"
                    if link_type == "ethernet"
                    else "Sin enlace de red (Wi-Fi o cable desconectado)"
                )
                next_states["net:link"] = ("high", "Enlace de Red", lmsg)
            elif not conn.get("gateway_ok", True):
                external_blocked = True
                next_states["net:gw"] = ("high", "Red Local", f"Router {conn.get('gateway_ip', '')} sin respuesta")
            elif not conn.get("internet_ok", True):
                external_blocked = True
                next_states["net:isp"] = ("high", "ISP / Internet", "Sin salida a Internet (probes caídos)")
            elif not conn.get("system_dns_ok", True) and conn.get("backup_ok", False):
                external_blocked = True
                sys_ips = ", ".join(conn.get("system_dns") or [])
                next_states["net:dns"] = (
                    "high",
                    f"DNS del equipo ({sys_ips})",
                    "DNS del sistema caído; Internet funciona (cambia a 1.1.1.1 / 8.8.8.8)",
                )
            elif not conn.get("dns_ok", True):
                external_blocked = True
                next_states["net:dns"] = ("high", "DNS", f"Fallo de resolución ({conn.get('dns_domain', '')})")
            elif conn.get("isp_ms") is not None:
                lsev = self._eval_threshold("isp_latency_ms", float(conn["isp_ms"]))
                if lsev != "ok":
                    isp_slow = True
                    next_states["net:lat"] = (lsev, "ISP / Internet", f"Internet lento / saturado ({conn['isp_ms']}ms)")

        # Cloud Webs & Healths (suppressed if local internet/ISP/DNS is down)
        disabled_items = set(self.cfg.get("disabled_items", []))
        for _, title, _, ok, _details, meta in cloud.get("web_items", []):
            if title in disabled_items or not meta.get("alert_enabled", True) or external_blocked:
                continue
            eps = meta.get("endpoints", [])
            if not ok and rules.get("endpoint_down", {}).get("enabled", True):
                down_eps = [e for e in eps if not e.get("ok")]
                msg = f"Sitio y {len(down_eps)} endpoints caídos" if down_eps else "Sitio Web caído / sin respuesta"
                next_states[f"web:down:{title}"] = ("disaster", title, msg)
                continue
            if ok:
                ssl_days = meta.get("ssl_days")
                if ssl_days is not None:
                    sev = self._eval_threshold("ssl_days", float(ssl_days))
                    if sev != "ok":
                        next_states[f"web:ssl:{title}"] = (sev, title, f"SSL expira en {ssl_days}d")
                ms = meta.get("ms")
                if ms is not None and not isp_slow:
                    sev = self._eval_threshold("latency_ms", float(ms))
                    if sev != "ok":
                        next_states[f"web:lat:{title}"] = (sev, title, f"Latencia alta ({ms}ms)")
            for ep in eps:
                if not ep.get("enabled", True) or not ep.get("alert_enabled", True):
                    continue
                ep_key = f"{title}:{ep.get('label', '')}"
                if ep_key in disabled_items:
                    continue
                if not ep.get("ok") and rules.get("endpoint_down", {}).get("enabled", True):
                    next_states[f"web:ep:{ep_key}"] = ("disaster", f"{title} {ep.get('label')}", "Servicio caído")

        for _, title, _, ok, _, meta in cloud.get("health_items", []):
            if title in disabled_items or not meta.get("alert_enabled", True):
                continue
            is_local = title.startswith("local:") or ":" in title
            if external_blocked and not is_local:
                continue
            if not ok and rules.get("endpoint_down", {}).get("enabled", True):
                next_states[f"health:down:{title}"] = ("disaster", title, "Servicio fallando / sin respuesta")
            elif ok and meta.get("ms") is not None and (is_local or not isp_slow):
                sev = self._eval_threshold("latency_ms", float(meta["ms"]))
                if sev != "ok":
                    next_states[f"health:lat:{title}"] = (sev, title, f"Latencia {meta['ms']}ms")

        # AWS VPS
        aws = cloud.get("aws", {})
        vps = aws.get("vps")
        if vps:
            mu, mt = vps.get("mem_used", 0), vps.get("mem_tot", 1)
            if mt:
                rpct = mu / mt * 100.0
                sev = self._eval_threshold("ram_pct", rpct)
                if sev != "ok":
                    next_states["aws:ram"] = (sev, "AWS VPS", f"RAM {rpct:.0f}%")
            dpct = float(str(vps.get("df_pct", "0%")).rstrip("%") or 0)
            sev = self._eval_threshold("disk_pct", dpct)
            if sev != "ok":
                next_states["aws:disk"] = (sev, "AWS VPS", f"Disco {dpct:.0f}%")
            if rules.get("container_unhealthy", {}).get("enabled", True):
                for cname, healthy, _ in vps.get("containers", []):
                    if not healthy:
                        next_states[f"aws:docker:{cname}"] = ("disaster", f"Docker {cname}", "Contenedor no saludable")

        # Extra Multi-Cloud / SSH Servers
        for srv in cloud.get("servers", []):
            if not srv.get("alert_enabled", True) or external_blocked:
                continue
            sname = srv.get("name", "Server")
            if not srv.get("ok") and rules.get("endpoint_down", {}).get("enabled", True):
                next_states[f"srv:down:{sname}"] = ("disaster", sname, "Servidor inaccesible (SSH)")
                continue
            svps = srv.get("vps") or {}
            srule = srv.get("alert_rule") or {}
            if svps.get("mem_tot"):
                rpct = svps.get("mem_used", 0) / svps["mem_tot"] * 100.0
                sev = self._eval_threshold("ram_pct", rpct, srule.get("ram_pct"))
                if sev != "ok":
                    next_states[f"srv:ram:{sname}"] = (sev, sname, f"RAM {rpct:.0f}%")
            if svps.get("df_pct"):
                dpct = float(str(svps.get("df_pct", "0%")).rstrip("%") or 0)
                sev = self._eval_threshold("disk_pct", dpct, srule.get("disk_pct"))
                if sev != "ok":
                    next_states[f"srv:disk:{sname}"] = (sev, sname, f"Disco {dpct:.0f}%")

        # Consecutive-failure hysteresis (prevents single-sample false alarms)
        confirm_n = max(1, int(self.cfg.get("confirm_samples", 1)))
        cloud_ts = cloud.get("collected_at")
        is_new_cloud = (cloud_ts is None) or (cloud_ts != self._last_cloud_ts)
        if cloud_ts is not None:
            self._last_cloud_ts = cloud_ts

        for old_k in list(self._fail_streaks.keys()):
            if old_k not in next_states:
                if not old_k.startswith(("web:", "health:", "aws:", "srv:", "net:")) or is_new_cloud:
                    self._fail_streaks.pop(old_k, None)

        confirmed_states: dict[str, tuple[str, str, str]] = {}
        for k, val in next_states.items():
            is_cloud_k = k.startswith(("web:", "health:", "aws:", "srv:", "net:"))
            if not is_cloud_k or is_new_cloud:
                self._fail_streaks[k] = self._fail_streaks.get(k, 0) + 1
            if self._fail_streaks.get(k, 0) >= confirm_n or k in self.active:
                confirmed_states[k] = val
        next_states = confirmed_states

        # Transition & Notifications
        cooldown = int(self.cfg.get("cooldown_sec", 300))
        notify_on = bool(self.cfg.get("notifications_enabled", True))
        sound_on = bool(self.cfg.get("sound_enabled", True))
        notify_resolved = bool(self.cfg.get("notify_resolved", True))
        muted_global = now < float(self.cfg.get("mute_until", 0.0))

        n_min = SEVERITY_ORDER.get(self.cfg.get("notify_min_severity", "warning"), 1)
        if self.cfg.get("notify_min_severity") == "none":
            n_min = 99
        s_min = SEVERITY_ORDER.get(self.cfg.get("sound_min_severity", "warning"), 1)
        if self.cfg.get("sound_min_severity") == "none":
            s_min = 99

        sound_to_play: str | None = None

        # Resolved alerts
        for old_key in list(self.active.keys()):
            if old_key not in next_states:
                old_item = self.active.pop(old_key)
                self.acked_keys.discard(old_key)
                if not old_item.acked and not muted_global and notify_resolved:
                    if notify_on and n_min < 99:
                        self._send_notification(
                            f"OK — {old_item.source}",
                            f"Resuelto: {old_item.message}",
                            urgency="low",
                            severity="ok",
                        )
                    if sound_on and s_min < 99 and sound_to_play is None:
                        sound_to_play = "resolved"

        # New or escalated alerts
        for k, (sev, src, msg) in next_states.items():
            prev = self.active.get(k)
            escalated = prev is None or SEVERITY_ORDER[sev] > SEVERITY_ORDER[prev.severity]
            since = prev.since if prev else now
            acked = k in self.acked_keys
            self.active[k] = AlertItem(key=k, severity=sev, source=src, message=msg, since=since, acked=acked)

            last_t = self.last_notified.get(k, 0.0)
            sev_rank = SEVERITY_ORDER.get(sev, 1)
            if not acked and not muted_global and (escalated or (now - last_t) >= cooldown):
                self.last_notified[k] = now
                if notify_on and sev_rank >= n_min:
                    sev_lbl = translator.t(f"sev_{sev}", sev.upper())
                    urg = "critical" if sev in ("high", "disaster") else "normal"
                    self._send_notification(f"[{sev_lbl}] {src}", msg, urgency=urg, severity=sev)
                if sound_on and sev_rank >= s_min:
                    if sound_to_play is None or sev_rank > SEVERITY_ORDER.get(sound_to_play, 0):
                        sound_to_play = sev

        if sound_to_play:
            sounds_cfg = self.cfg.get("sounds", {})
            chosen = sounds_cfg.get(sound_to_play, "02_soft_marimba.wav")
            self.play_sound(chosen)

        return sorted(self.active.values(), key=lambda a: SEVERITY_ORDER[a.severity], reverse=True)

    @staticmethod
    def play_sound(sound_file: str = "02_soft_marimba.wav"):
        sounds_dir = Path(__file__).resolve().parent.parent.parent / "assets" / "sounds"
        wav_path = sounds_dir / sound_file
        if not wav_path.is_file():
            wav_path = sounds_dir / "02_soft_marimba.wav"
        if not wav_path.is_file():
            return
        player = shutil.which("pw-play") or shutil.which("paplay") or shutil.which("aplay")
        if not player:
            return
        try:
            subprocess.Popen(
                [player, str(wav_path)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            pass

    @staticmethod
    def _send_notification(title: str, body: str, urgency: str = "normal", severity: str = "warning"):
        icons_dir = Path(__file__).resolve().parent.parent.parent / "assets" / "icons"
        sev_icon = icons_dir / f"sihiza-alert-{severity}.svg"
        icon_arg = str(sev_icon) if sev_icon.is_file() else "sihiza-hud"

        # Native D-Bus org.freedesktop.Notifications (no notify-send CLI required)
        try:
            from gi.repository import Gio, GLib

            bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
            urg_byte = 2 if urgency == "critical" else (0 if urgency == "low" else 1)
            params = GLib.Variant(
                "(susssasa{sv}i)",
                (
                    "Sihiza HUD",
                    0,
                    icon_arg,
                    title,
                    body,
                    [],
                    {"urgency": GLib.Variant("y", urg_byte)},
                    5000,
                ),
            )
            bus.call_sync(
                "org.freedesktop.Notifications",
                "/org/freedesktop/Notifications",
                "org.freedesktop.Notifications",
                "Notify",
                params,
                None,
                Gio.DBusCallFlags.NONE,
                1500,
                None,
            )
            return
        except Exception:
            pass
        if shutil.which("notify-send"):
            try:
                subprocess.Popen(
                    ["notify-send", "-a", "Sihiza HUD", "-u", urgency, "-i", icon_arg, title, body],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except Exception:
                pass
