import json
import os

DEFAULT_CFG_DIR = os.path.expanduser("~/.config/sihiza-hud")

SECTIONS_ORDER = ["local", "aws", "web", "health", "security", "alerts"]

DEFAULT_UI = {
    "lang": "es",
    "mode": "unified",
    "accent": "#58a6ff",
    "bg_color": "#0d1117",
    "card_color": "#161b22",
    "opacity": 0.94,
    "font_size": 11,
    "border_radius": 12,
    "compact": False,
    "always_on_top": False,
    "visible": True,
    "local_interval_sec": 3,
    "cloud_interval_sec": 30,
    "aws_interval_sec": 120,
    "ss_every_n_ticks": 2,
    "pause_ss_when_hidden": True,
    "perf_profile": "balanced",
    "enabled_sections": ["local", "aws", "web", "health", "security", "alerts"],
    "positions": {},
}

PERF_PRESETS: dict[str, dict] = {
    "eco": {
        "local_interval_sec": 5,
        "cloud_interval_sec": 60,
        "aws_interval_sec": 300,
        "ss_every_n_ticks": 4,
        "pause_ss_when_hidden": True,
    },
    "balanced": {
        "local_interval_sec": 3,
        "cloud_interval_sec": 30,
        "aws_interval_sec": 120,
        "ss_every_n_ticks": 2,
        "pause_ss_when_hidden": True,
    },
    "turbo": {
        "local_interval_sec": 1,
        "cloud_interval_sec": 10,
        "aws_interval_sec": 60,
        "ss_every_n_ticks": 1,
        "pause_ss_when_hidden": False,
    },
}

DEFAULT_CATEGORIES = {
    "local_workstation": {
        "name": "Equipos Locales",
        "template": "Linux Desktop / Kernel",
        "icon": "💻",
        "default_triggers": ["cpu_pct", "ram_pct", "disk_pct"],
    },
    "remote_server": {
        "name": "Servidores Remotos",
        "template": "Linux SSH / Cloud / Docker",
        "icon": "☁",
        "default_triggers": ["cpu_pct", "ram_pct", "disk_pct", "container_unhealthy"],
    },
    "web_api": {
        "name": "Sitios Web & APIs",
        "template": "HTTPS + SSL + JSON Health",
        "icon": "🌐",
        "default_triggers": ["endpoint_down", "ssl_days", "latency_ms"],
    },
    "local_service": {
        "name": "Servicios Locales",
        "template": "Puerto TCP / HTTP Local",
        "icon": "⚙",
        "default_triggers": ["endpoint_down", "latency_ms"],
    },
    "connectivity": {
        "name": "Red / ISP / DNS",
        "template": "Wi-Fi + Gateway + ISP + DNS",
        "icon": "📶",
        "default_triggers": ["wifi_signal", "isp_latency_ms"],
    },
}

DEFAULT_TARGETS = {
    "categories": DEFAULT_CATEGORIES,
    "connectivity": {
        "enabled": True,
        "name": "Internet / ISP & Wi-Fi",
        "use_system_dns": True,
        "dns_probes": ["1.1.1.1", "8.8.8.8"],
        "dns_test_domain": "cloudflare.com",
        "timeout_sec": 2.0,
        "check_wifi": True,
        "alert_enabled": True,
    },
    "local_disks": [
        {"label": "NVMe /", "path": "/", "alert_enabled": True}
    ],
    "cloud": [],
    "local_services": [],
    "servers": [],
    "aws": {"enabled": False, "region": "us-east-1", "instance_name": ""},
    "rclone_service": {"enabled": False, "service": "onedrive.service", "mount_path": ""},
}

DEFAULT_ALERTS = {
    "notifications_enabled": True,
    "sound_enabled": True,
    "notify_min_severity": "warning",
    "sound_min_severity": "warning",
    "tray_min_severity": "warning",
    "notify_resolved": True,
    "mute_until": 0.0,
    "cooldown_sec": 300,
    "confirm_samples": 2,
    "disabled_items": [],
    "sounds": {
        "warning": "02_soft_marimba.wav",
        "high": "05_normal_chime.wav",
        "disaster": "09_critical_klaxon.wav",
        "resolved": "03_soft_resolved.wav",
    },
    "rules": {
        "cpu_pct": {"enabled": True, "warning": 75.0, "high": 88.0, "disaster": 96.0},
        "ram_pct": {"enabled": True, "warning": 80.0, "high": 90.0, "disaster": 96.0},
        "disk_pct": {"enabled": True, "warning": 80.0, "high": 90.0, "disaster": 95.0},
        "ssl_days": {"enabled": True, "warning": 21.0, "high": 7.0, "disaster": 2.0, "op": "lt"},
        "latency_ms": {"enabled": True, "warning": 1000.0, "high": 2500.0, "disaster": 5000.0},
        "endpoint_down": {"enabled": True},
        "container_unhealthy": {"enabled": True},
        "wifi_signal": {"enabled": True, "warning": -72.0, "high": -80.0, "disaster": -88.0, "op": "lt"},
        "isp_latency_ms": {"enabled": True, "warning": 120.0, "high": 300.0, "disaster": 800.0},
    },
}


def load_json(path: str, default: dict) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return json.loads(json.dumps(default))


def save_json(path: str, data: dict):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


class ConfigStore:
    def __init__(self, cfg_dir: str | None = None):
        self.cfg_dir = os.path.abspath(os.path.expanduser(cfg_dir or DEFAULT_CFG_DIR))
        os.makedirs(self.cfg_dir, exist_ok=True)
        self.ui_path = os.path.join(self.cfg_dir, "ui.json")
        self.targets_path = os.path.join(self.cfg_dir, "targets.json")
        self.alerts_path = os.path.join(self.cfg_dir, "alerts.json")

        self.ui = {**DEFAULT_UI, **load_json(self.ui_path, {})}
        loaded_targets = load_json(self.targets_path, {})
        self.targets = {**DEFAULT_TARGETS, **loaded_targets}
        self.targets["categories"] = {
            **DEFAULT_CATEGORIES,
            **loaded_targets.get("categories", {}),
        }
        loaded_alerts = load_json(self.alerts_path, {})
        self.alerts = {
            **DEFAULT_ALERTS,
            **loaded_alerts,
            "rules": {**DEFAULT_ALERTS["rules"], **loaded_alerts.get("rules", {})},
        }

    def save_ui(self):
        save_json(self.ui_path, self.ui)

    def save_targets(self):
        save_json(self.targets_path, self.targets)

    def save_alerts(self):
        save_json(self.alerts_path, self.alerts)

    def reset_defaults(self, keep_targets: bool = True):
        self.ui = json.loads(json.dumps(DEFAULT_UI))
        self.alerts = json.loads(json.dumps(DEFAULT_ALERTS))
        self.save_ui()
        self.save_alerts()
        if not keep_targets:
            self.targets = json.loads(json.dumps(DEFAULT_TARGETS))
            self.save_targets()
