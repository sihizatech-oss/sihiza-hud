import json
import tempfile
import unittest
from pathlib import Path

from sihiza_hud import __version__
from sihiza_hud.alerts import AlertEngine
from sihiza_hud.cli import build_parser
from sihiza_hud.collectors import discover_host_items, fmt_rate, read_cpu_temp, read_gpu_info
from sihiza_hud.config import DEFAULT_CATEGORIES, ConfigStore
from sihiza_hud.i18n import Translator
from sihiza_hud.zabbix_io import BUILTIN_TEMPLATES, export_zabbix_json, export_zabbix_xml, import_zabbix_data, install_builtin_template, load_templates_dir


class CoreTests(unittest.TestCase):
    def test_translator_es_en(self):
        tr = Translator("es")
        codes = [c for c, _ in tr.available_languages()]
        self.assertIn("es", codes)
        self.assertIn("en", codes)
        es_val = tr.t("sec_local")
        tr.set_lang("en")
        en_val = tr.t("sec_local")
        self.assertTrue(es_val)
        self.assertTrue(en_val)
        self.assertNotEqual(es_val, en_val)

    def test_config_store_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = ConfigStore(tmp)
            self.assertEqual(cfg.ui["mode"], "unified")
            cfg.ui["accent"] = "#3fb950"
            cfg.save_ui()
            cfg.save_targets()
            cfg.save_alerts()

            cfg2 = ConfigStore(tmp)
            self.assertEqual(cfg2.ui["accent"], "#3fb950")
            self.assertTrue(Path(tmp, "targets.json").exists())
            self.assertTrue(Path(tmp, "alerts.json").exists())

    def test_alert_engine_thresholds_and_ack(self):
        tr = Translator("en")
        cfg = {
            "notifications_enabled": False,
            "cooldown_sec": 60,
            "rules": {
                "cpu_pct": {"enabled": True, "warning": 70.0, "high": 85.0, "disaster": 95.0},
                "ram_pct": {"enabled": True, "warning": 80.0, "high": 90.0, "disaster": 96.0},
                "disk_pct": {"enabled": True, "warning": 80.0, "high": 90.0, "disaster": 95.0},
            },
        }
        eng = AlertEngine(cfg)
        alerts = eng.evaluate(
            {
                "local": {"cpu_pct": 91.0, "ram_pct": 50.0, "disk_pcts": []},
                "cloud": {},
            },
            tr,
        )
        self.assertEqual(len(alerts), 1)
        self.assertEqual(alerts[0].severity, "high")
        eng.ack(alerts[0].key)
        self.assertTrue(alerts[0].acked)

    def test_fmt_rate(self):
        self.assertEqual(fmt_rate(512), "512 B/s")
        self.assertTrue(fmt_rate(2048).endswith("KB/s"))

    def test_cli_parser(self):
        parser = build_parser()
        args = parser.parse_args(["--mode", "split", "--settings"])
        self.assertEqual(args.mode, "split")
        self.assertTrue(args.settings)
        self.assertEqual(__version__, "1.0.0")

    def test_zabbix_xml_json_roundtrip(self):
        targets = {
            "cloud": [{"id": "demo", "name": "Demo Web", "base_url": "https://example.com", "endpoints": [{"path": "/", "label": "Web"}, {"path": "/health", "label": "Health"}]}],
            "local_services": [{"name": "API", "port": 8000, "path": "/"}],
            "servers": [{"name": "Azure VPS", "provider": "azure", "host": "10.0.0.5", "port": 22}],
        }
        xml_str = export_zabbix_xml(targets, {})
        imp_xml = import_zabbix_data(xml_str, "export.xml")
        self.assertEqual(imp_xml["summary"]["websites"], 1)
        self.assertEqual(imp_xml["summary"]["services"], 1)
        self.assertEqual(imp_xml["summary"]["servers"], 1)

        j_str = json.dumps(export_zabbix_json(targets, {}))
        imp_json = import_zabbix_data(j_str, "export.json")
        self.assertEqual(imp_json["summary"]["websites"], 1)
        self.assertEqual(imp_json["summary"]["services"], 1)
        self.assertEqual(imp_json["summary"]["servers"], 1)

    def test_templates_dir_autoload_and_hardware_fallbacks(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpl_dir = Path(tmp, "templates")
            tpl_dir.mkdir()
            (tpl_dir / "sample.xml").write_text(
                export_zabbix_xml({"cloud": [{"id": "t1", "name": "T1", "base_url": "https://example.org", "endpoints": [{"path": "/", "label": "Web"}]}], "local_services": [], "servers": []}, {}),
                encoding="utf-8",
            )
            t_dict = {"cloud": [], "local_services": [], "servers": []}
            a_dict = {"rules": {}}
            self.assertEqual(load_templates_dir(tmp, t_dict, a_dict), 1)
            self.assertEqual(load_templates_dir(tmp, t_dict, a_dict), 0)
        # Ensure sysfs/multi-GPU readers never crash regardless of hardware
        temp = read_cpu_temp()
        self.assertTrue(temp is None or isinstance(temp, float))
        gpu = read_gpu_info()
        self.assertTrue(gpu is None or "text" in gpu)
        self.assertIn("web_api", DEFAULT_CATEGORIES)
        self.assertGreaterEqual(len(BUILTIN_TEMPLATES), 15)
        with tempfile.TemporaryDirectory() as tmp2:
            p = install_builtin_template("postgres", tmp2)
            self.assertTrue(Path(p).is_file())
        yaml_sample = (
            "zabbix_export:\n"
            "  version: '7.0'\n"
            "  templates:\n"
            "    - name: Demo\n"
            "      items:\n"
            "        - name: CPU\n"
            "          key: system.cpu.util\n"
            "          triggers:\n"
            "            - expression: 'last(/Demo/system.cpu.util)>85'\n"
            "              priority: HIGH\n"
        )
        imp_yml = import_zabbix_data(yaml_sample, "demo.yaml")
        self.assertEqual(imp_yml["rules"]["cpu_pct"]["high"], 85.0)
        local_found = discover_host_items("host_local", {})
        self.assertTrue(isinstance(local_found, list))

    def test_connectivity_root_cause_suppresses_external_alerts(self):
        tr = Translator("es")
        eng = AlertEngine({"notifications_enabled": False, "sound_enabled": False, "rules": {"endpoint_down": {"enabled": True}}})
        alerts = eng.evaluate(
            {
                "local": {},
                "cloud": {
                    "connectivity": {"enabled": True, "gateway_ok": True, "internet_ok": False, "dns_ok": False},
                    "web_items": [("web:example.com", "example.com", "ERR", False, [], {"alert_enabled": True, "endpoints": []})],
                    "servers": [{"name": "VPS", "ok": False, "alert_enabled": True}],
                },
            },
            tr,
        )
        keys = [a.key for a in alerts]
        self.assertEqual(keys, ["net:isp"])

    def test_system_dns_down_with_backup_up_and_wired_link(self):
        tr = Translator("es")
        eng = AlertEngine({
            "notifications_enabled": False,
            "sound_enabled": False,
            "rules": {
                "endpoint_down": {"enabled": True},
                "wifi_signal": {"enabled": True, "warning": -72.0, "high": -80.0, "disaster": -88.0, "op": "lt"},
            },
        })
        # Case 1: Wired Ethernet is active -> weak Wi-Fi ignored, system DNS down while backup up -> net:dns
        alerts = eng.evaluate(
            {
                "local": {},
                "cloud": {
                    "connectivity": {
                        "enabled": True,
                        "link": {"type": "ethernet", "iface": "enp4s0", "carrier": True, "speed_mbps": 1000},
                        "link_ok": True,
                        "wifi": {"iface": "wlp3s0", "pct": 20, "dbm": -85.0},
                        "gateway_ok": True,
                        "internet_ok": True,
                        "system_dns": ["192.168.1.1"],
                        "system_dns_ok": False,
                        "backup_ok": True,
                        "dns_ok": False,
                    },
                    "web_items": [("web:example.com", "example.com", "ERR", False, [], {"alert_enabled": True, "endpoints": []})],
                },
            },
            tr,
        )
        self.assertEqual([a.key for a in alerts], ["net:dns"])
        self.assertIn("1.1.1.1", alerts[0].message)

        # Case 2: Wired Ethernet unplugged -> net:link suppresses external alerts
        alerts2 = eng.evaluate(
            {
                "local": {},
                "cloud": {
                    "connectivity": {
                        "enabled": True,
                        "link": {"type": "ethernet", "iface": "enp4s0", "carrier": False},
                        "link_ok": False,
                        "gateway_ok": False,
                    },
                    "web_items": [("web:example.com", "example.com", "ERR", False, [], {"alert_enabled": True, "endpoints": []})],
                },
            },
            tr,
        )
        self.assertEqual([a.key for a in alerts2], ["net:link"])

    def test_hysteresis_and_zabbix_timeout(self):
        yaml_to = (
            "zabbix_export:\n"
            "  hosts:\n"
            "    - host: svc\n"
            "      items:\n"
            "        - key: 'net.tcp.service[http,127.0.0.1,8080]'\n"
            "          timeout: 12s\n"
        )
        imp = import_zabbix_data(yaml_to, "to.yaml")
        self.assertEqual(imp["local_services"][0]["timeout"], 12.0)

        tr = Translator("es")
        eng = AlertEngine({"notifications_enabled": False, "sound_enabled": False, "confirm_samples": 2, "rules": {"endpoint_down": {"enabled": True}}})
        snap1 = {"local": {}, "cloud": {"collected_at": 1.0, "web_items": [("web:a", "a.com", "ERR", False, [], {"alert_enabled": True, "endpoints": []})]}}
        # Same cloud sample repeated on local tick must NOT trigger
        self.assertEqual(eng.evaluate(snap1, tr), [])
        self.assertEqual(eng.evaluate(snap1, tr), [])
        # Second distinct cloud sample confirms real outage
        snap2 = {"local": {}, "cloud": {"collected_at": 2.0, "web_items": [("web:a", "a.com", "ERR", False, [], {"alert_enabled": True, "endpoints": []})]}}
        self.assertEqual([a.key for a in eng.evaluate(snap2, tr)], ["web:down:a.com"])


if __name__ == "__main__":
    unittest.main()
