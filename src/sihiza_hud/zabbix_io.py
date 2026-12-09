from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone


def _parse_threshold(expr: str) -> float | None:
    m = re.search(r"[><]=?\s*([0-9]+(?:\.[0-9]+)?)", expr or "")
    return float(m.group(1)) if m else None


def _parse_zabbix_timeout(raw, default: float = 8.0) -> float:
    """Parse Zabbix timeout strings like '15s', '1m', '500ms', or numeric seconds."""
    if raw is None or raw == "":
        return default
    s = str(raw).strip().lower()
    m = re.fullmatch(r"([0-9]+(?:\.[0-9]+)?)\s*(ms|s|m|h)?", s)
    if not m:
        return default
    val = float(m.group(1))
    unit = m.group(2) or "s"
    if unit == "ms":
        return max(0.5, val / 1000.0)
    if unit == "m":
        return max(1.0, val * 60.0)
    if unit == "h":
        return max(1.0, val * 3600.0)
    return max(0.5, val)


def _map_priority(prio: str) -> str:
    p = (prio or "").upper()
    if p in ("DISASTER", "5"):
        return "disaster"
    if p in ("HIGH", "4"):
        return "high"
    return "warning"


def _parse_zabbix_yaml_fallback(raw_text: str) -> dict:
    """Lightweight fallback parser for Zabbix YAML exports when PyYAML is not installed."""
    rules: dict = {}
    cloud, local_services, servers = [], [], []
    cur_key = ""
    cur_expr = ""
    cur_timeout = 5.0
    for line in raw_text.splitlines():
        s = line.strip()
        if s.startswith("- "):
            s = s[2:].strip()
        if s.startswith("key:"):
            cur_key = s.split(":", 1)[1].strip().strip("'\"")
            cur_timeout = 5.0
            m_tcp = re.search(r"net\.tcp\.service\[https?,([^,\]]+),(\d+)\]", cur_key)
            if m_tcp:
                local_services.append({"name": cur_key, "port": int(m_tcp.group(2)), "path": "/", "timeout": cur_timeout, "alert_enabled": True})
        elif s.startswith("timeout:"):
            cur_timeout = _parse_zabbix_timeout(s.split(":", 1)[1].strip().strip("'\""), 5.0)
            if local_services and local_services[-1]["name"] == cur_key:
                local_services[-1]["timeout"] = cur_timeout
        elif s.startswith("expression:"):
            cur_expr = s.split(":", 1)[1].strip().strip("'\"")
        elif s.startswith("priority:") and cur_expr:
            prio = s.split(":", 1)[1].strip().strip("'\"")
            _apply_trigger_rule(cur_key, cur_expr, prio, rules)
            cur_expr = ""
    return {
        "cloud": cloud,
        "local_services": local_services,
        "servers": servers,
        "rules": rules,
        "summary": {"websites": 0, "services": len(local_services), "servers": 0, "triggers": len(rules)},
    }


def import_zabbix_data(raw_text: str, filename: str = "") -> dict:
    """Parse Zabbix export (XML, JSON, or YAML) into Sihiza HUD targets & alert rules."""
    text = raw_text.lstrip()
    low = filename.lower()
    if low.endswith(".json") or text.startswith("{"):
        doc = json.loads(raw_text)
        root = doc.get("zabbix_export", doc)
        return _from_dict_export(root)
    if low.endswith((".yaml", ".yml")) or text.startswith("zabbix_export:"):
        try:
            import yaml  # type: ignore

            doc = yaml.safe_load(raw_text) or {}
            root = doc.get("zabbix_export", doc) if isinstance(doc, dict) else {}
            return _from_dict_export(root)
        except ImportError:
            return _parse_zabbix_yaml_fallback(raw_text)
    el = ET.fromstring(raw_text)
    return _from_xml_export(el)


def import_zabbix_file(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return import_zabbix_data(f.read(), path)


def _from_dict_export(root: dict) -> dict:
    cloud, local_services, servers = [], [], []
    rules: dict = {}
    triggers_count = 0

    for host in root.get("hosts", []):
        hname = host.get("name") or host.get("host") or "Host"
        ifaces = host.get("interfaces", [])
        addr = ""
        if ifaces:
            addr = ifaces[0].get("dns") or ifaces[0].get("ip") or ""

        added_as_web = False
        for ht in host.get("httptests", []):
            steps = ht.get("steps", [])
            if not steps:
                continue
            first_url = steps[0].get("url", "")
            if first_url.startswith(("http://", "https://")):
                base = "/".join(first_url.split("/")[:3])
                ht_to = _parse_zabbix_timeout(steps[0].get("timeout") or ht.get("timeout"), 8.0)
                eps = [{"path": "/", "label": "Web", "timeout": ht_to, "enabled": True, "alert_enabled": True}]
                for st in steps:
                    u = st.get("url", "")
                    path = "/" + "/".join(u.split("/")[3:]) if len(u.split("/")) > 3 else "/"
                    if path != "/":
                        st_to = _parse_zabbix_timeout(st.get("timeout") or ht.get("timeout"), ht_to)
                        eps.append({"label": st.get("name", path), "path": path, "kind": "http", "timeout": st_to, "enabled": True, "alert_enabled": True})
                cloud.append({"id": hname.lower().replace(" ", "_"), "name": hname, "base_url": base, "timeout": ht_to, "alert_enabled": True, "endpoints": eps})
                added_as_web = True

        for it in host.get("items", []):
            key = it.get("key", "")
            it_to = _parse_zabbix_timeout(it.get("timeout"), 5.0)
            m_tcp = re.search(r"net\.tcp\.service\[https?,([^,\]]+),(\d+)\]", key)
            if m_tcp:
                local_services.append({"name": it.get("name", hname), "port": int(m_tcp.group(2)), "path": "/", "timeout": it_to, "alert_enabled": True})
            for tr in it.get("triggers", []):
                triggers_count += 1
                _apply_trigger_rule(key, tr.get("expression", ""), tr.get("priority", ""), rules)

        for tr in host.get("triggers", []):
            triggers_count += 1
            _apply_trigger_rule("", tr.get("expression", ""), tr.get("priority", ""), rules)

        if not added_as_web and addr and addr != "127.0.0.1" and host.get("host") != "localhost":
            servers.append({"name": hname, "provider": "ssh", "host": addr, "ssh_user": "ubuntu", "enabled": True, "alert_enabled": True})

    for tpl in root.get("templates", []):
        for it in tpl.get("items", []):
            key = it.get("key", "")
            for tr in it.get("triggers", []):
                triggers_count += 1
                _apply_trigger_rule(key, tr.get("expression", ""), tr.get("priority", ""), rules)

    return {
        "cloud": cloud,
        "local_services": local_services,
        "servers": servers,
        "rules": rules,
        "summary": {
            "websites": len(cloud),
            "services": len(local_services),
            "servers": len(servers),
            "triggers": triggers_count,
        },
    }


def _from_xml_export(el: ET.Element) -> dict:
    cloud, local_services, servers = [], [], []
    rules: dict = {}
    triggers_count = 0

    for host in el.findall(".//hosts/host"):
        hname = (host.findtext("name") or host.findtext("host") or "Host").strip()
        iface = host.find("./interfaces/interface")
        addr = ""
        if iface is not None:
            addr = (iface.findtext("dns") or iface.findtext("ip") or "").strip()

        added_as_web = False
        for ht in host.findall("./httptests/httptest"):
            steps = ht.findall("./steps/step")
            if not steps:
                continue
            first_url = (steps[0].findtext("url") or "").strip()
            if first_url.startswith(("http://", "https://")):
                base = "/".join(first_url.split("/")[:3])
                eps = [{"path": "/", "label": "Web"}]
                for st in steps:
                    u = (st.findtext("url") or "").strip()
                    path = "/" + "/".join(u.split("/")[3:]) if len(u.split("/")) > 3 else "/"
                    if path != "/":
                        eps.append({"label": (st.findtext("name") or path).strip(), "path": path, "kind": "http", "alert_enabled": True})
                cloud.append({"id": hname.lower().replace(" ", "_"), "name": hname, "base_url": base, "alert_enabled": True, "endpoints": eps})
                added_as_web = True

        for it in host.findall("./items/item"):
            key = (it.findtext("key") or "").strip()
            iname = (it.findtext("name") or hname).strip()
            m_tcp = re.search(r"net\.tcp\.service\[https?,([^,\]]+),(\d+)\]", key)
            if m_tcp:
                local_services.append({"name": iname, "port": int(m_tcp.group(2)), "path": "/", "alert_enabled": True})
            for tr in it.findall("./triggers/trigger"):
                triggers_count += 1
                _apply_trigger_rule(key, tr.findtext("expression") or "", tr.findtext("priority") or "", rules)

        if not added_as_web and addr and addr != "127.0.0.1" and (host.findtext("host") or "").strip() != "localhost":
            servers.append({"name": hname, "provider": "ssh", "host": addr, "ssh_user": "ubuntu", "enabled": True, "alert_enabled": True})

    for tr in el.findall(".//triggers/trigger"):
        triggers_count += 1
        _apply_trigger_rule("", tr.findtext("expression") or "", tr.findtext("priority") or "", rules)

    return {
        "cloud": cloud,
        "local_services": local_services,
        "servers": servers,
        "rules": rules,
        "summary": {
            "websites": len(cloud),
            "services": len(local_services),
            "servers": len(servers),
            "triggers": triggers_count,
        },
    }


def _apply_trigger_rule(key: str, expr: str, prio: str, rules: dict) -> None:
    val = _parse_threshold(expr)
    if val is None:
        return
    lvl = _map_priority(prio)
    low_k = (key + " " + expr).lower()
    if "cpu" in low_k:
        rules.setdefault("cpu_pct", {})[lvl] = val
    elif "memory" in low_k or "mem" in low_k or "ram" in low_k:
        rules.setdefault("ram_pct", {})[lvl] = val
    elif "vfs.fs" in low_k or "disk" in low_k:
        rules.setdefault("disk_pct", {})[lvl] = val


def export_zabbix_json(targets: dict, alerts: dict) -> dict:
    hosts = []
    for srv in targets.get("servers", []):
        hosts.append({
            "host": srv.get("name", "server").lower().replace(" ", "_"),
            "name": srv.get("name", "Server"),
            "interfaces": [{"type": "AGENT", "ip": srv.get("host", "127.0.0.1"), "port": str(srv.get("port", 22))}],
            "items": [
                {"name": "CPU utilization", "key": "system.cpu.util"},
                {"name": "Memory utilization", "key": "vm.memory.size[pused]"},
                {"name": "Disk utilization", "key": "vfs.fs.size[/,pused]"},
            ],
        })

    for site in targets.get("cloud", []):
        base = site.get("base_url", "").rstrip("/")
        host_dns = site.get("ssl_host") or base.replace("https://", "").replace("http://", "").split("/")[0]
        steps = []
        for idx, ep in enumerate(site.get("endpoints", [{"path": "/", "label": "Web"}]), start=1):
            steps.append({"name": ep.get("label", "Web"), "url": f"{base}{ep.get('path', '/')}", "status_codes": "200", "no": str(idx)})
        hosts.append({
            "host": site.get("id", host_dns),
            "name": site.get("name", host_dns),
            "interfaces": [{"type": "AGENT", "dns": host_dns, "useip": "NO", "port": "443"}],
            "httptests": [{"name": site.get("name", host_dns), "steps": steps}],
        })

    if targets.get("local_services"):
        svc_items = [
            {"name": svc.get("name", "Service"), "key": f"net.tcp.service[http,127.0.0.1,{svc.get('port', 80)}]"}
            for svc in targets["local_services"]
        ]
        hosts.append({
            "host": "localhost",
            "name": "PC Local",
            "interfaces": [{"type": "AGENT", "ip": "127.0.0.1", "port": "10050"}],
            "items": svc_items,
        })

    return {
        "zabbix_export": {
            "version": "7.0",
            "export_time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "hosts": hosts,
        }
    }


def export_zabbix_xml(targets: dict, alerts: dict) -> str:
    data = export_zabbix_json(targets, alerts)["zabbix_export"]
    root = ET.Element("zabbix_export")
    ET.SubElement(root, "version").text = data["version"]
    ET.SubElement(root, "export_time").text = data["export_time"]
    hosts_el = ET.SubElement(root, "hosts")

    for h in data["hosts"]:
        he = ET.SubElement(hosts_el, "host")
        ET.SubElement(he, "host").text = h["host"]
        ET.SubElement(he, "name").text = h["name"]
        ifaces_el = ET.SubElement(he, "interfaces")
        for inf in h.get("interfaces", []):
            ie = ET.SubElement(ifaces_el, "interface")
            for k, v in inf.items():
                ET.SubElement(ie, k).text = str(v)
        if h.get("items"):
            items_el = ET.SubElement(he, "items")
            for it in h["items"]:
                ite = ET.SubElement(items_el, "item")
                ET.SubElement(ite, "name").text = it["name"]
                ET.SubElement(ite, "key").text = it["key"]
        if h.get("httptests"):
            hts_el = ET.SubElement(he, "httptests")
            for ht in h["httptests"]:
                hte = ET.SubElement(hts_el, "httptest")
                ET.SubElement(hte, "name").text = ht["name"]
                steps_el = ET.SubElement(hte, "steps")
                for st in ht.get("steps", []):
                    ste = ET.SubElement(steps_el, "step")
                    for k, v in st.items():
                        ET.SubElement(ste, k).text = str(v)

    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="unicode", xml_declaration=True)


def load_templates_dir(cfg_dir: str, targets: dict, alerts: dict) -> int:
    """Auto-load any .xml or .json Zabbix templates in <cfg_dir>/templates without duplicating."""
    import os

    tpl_dir = os.path.join(cfg_dir, "templates")
    os.makedirs(tpl_dir, exist_ok=True)
    added = 0
    seen_urls = {s.get("base_url") for s in targets.get("cloud", [])}
    seen_ports = {s.get("port") for s in targets.get("local_services", [])}
    seen_hosts = {s.get("host") for s in targets.get("servers", [])}

    for fn in sorted(os.listdir(tpl_dir)):
        if not fn.lower().endswith((".xml", ".json", ".yaml", ".yml")):
            continue
        try:
            imp = import_zabbix_file(os.path.join(tpl_dir, fn))
        except Exception:
            continue
        for w in imp.get("cloud", []):
            if w.get("base_url") not in seen_urls:
                targets.setdefault("cloud", []).append(w)
                seen_urls.add(w.get("base_url"))
                added += 1
        for sv in imp.get("local_services", []):
            if sv.get("port") not in seen_ports:
                targets.setdefault("local_services", []).append(sv)
                seen_ports.add(sv.get("port"))
                added += 1
        for sr in imp.get("servers", []):
            if sr.get("host") not in seen_hosts:
                targets.setdefault("servers", []).append(sr)
                seen_hosts.add(sr.get("host"))
                added += 1
        for rk, rv in imp.get("rules", {}).items():
            alerts.setdefault("rules", {}).setdefault(rk, {}).update(rv)
    return added


BUILTIN_TEMPLATES: list[dict] = [
    {"id": "linux_server", "name": "🐧 Linux Server (CPU, RAM, Disco, SSH)", "kind": "server", "port": 22, "rules": {"cpu_pct": {"warning": 75, "high": 88, "disaster": 95}, "ram_pct": {"warning": 80, "high": 90, "disaster": 96}}},
    {"id": "aws_vps", "name": "☁ AWS Lightsail / EC2 VPS", "kind": "server", "port": 22, "rules": {"cpu_pct": {"warning": 70, "high": 85, "disaster": 95}}},
    {"id": "azure_gcp", "name": "☁ Azure / GCP Cloud VM", "kind": "server", "port": 22, "rules": {"ram_pct": {"warning": 80, "high": 90, "disaster": 96}}},
    {"id": "website_ssl", "name": "🌐 Website HTTPS + SSL Expiry", "kind": "web", "url": "https://example.com", "rules": {"ssl_days": {"warning": 21, "high": 7, "disaster": 2, "op": "lt"}}},
    {"id": "rest_api", "name": "🔌 REST API / FastAPI Health JSON", "kind": "web", "url": "https://api.example.com", "path": "/health", "rules": {"latency_ms": {"warning": 800, "high": 2000, "disaster": 4000}}},
    {"id": "nginx_caddy", "name": "🛡 Nginx / Caddy Reverse Proxy", "kind": "local_svc", "port": 80, "path": "/"},
    {"id": "docker_host", "name": "🐳 Docker Host & Containers", "kind": "local_svc", "port": 2375, "path": "/_ping"},
    {"id": "postgres", "name": "🐘 PostgreSQL Database (:5432)", "kind": "local_svc", "port": 5432, "path": "/"},
    {"id": "mysql", "name": "🐬 MySQL / MariaDB (:3306)", "kind": "local_svc", "port": 3306, "path": "/"},
    {"id": "redis", "name": "⚡ Redis Cache (:6379)", "kind": "local_svc", "port": 6379, "path": "/"},
    {"id": "qdrant", "name": "🧭 Qdrant Vector DB (:6333)", "kind": "local_svc", "port": 6333, "path": "/healthz"},
    {"id": "ollama_llamacpp", "name": "🧠 Ollama / llama.cpp LLM (:8081)", "kind": "local_svc", "port": 8081, "path": "/health"},
    {"id": "node_app", "name": "🟢 Node.js / Express App (:3000)", "kind": "local_svc", "port": 3000, "path": "/health"},
    {"id": "python_uvicorn", "name": "🐍 Python / Uvicorn Service (:8000)", "kind": "local_svc", "port": 8000, "path": "/health"},
    {"id": "grafana_prom", "name": "📊 Prometheus / Grafana (:9090)", "kind": "local_svc", "port": 9090, "path": "/-/healthy"},
]


def install_builtin_template(tpl_id: str, cfg_dir: str) -> str:
    """Materialize a built-in Zabbix-compatible XML template into <cfg_dir>/templates/."""
    import os

    tpl = next((t for t in BUILTIN_TEMPLATES if t["id"] == tpl_id), None)
    if not tpl:
        raise ValueError(f"Unknown template: {tpl_id}")

    t_targets: dict = {"cloud": [], "local_services": [], "servers": []}
    if tpl["kind"] == "web":
        eps = [{"path": "/", "label": "Web"}]
        if tpl.get("path") and tpl["path"] != "/":
            eps.append({"path": tpl["path"], "label": tpl["path"]})
        t_targets["cloud"].append({"id": tpl["id"], "name": tpl["name"], "base_url": tpl.get("url", "https://example.com"), "endpoints": eps})
    elif tpl["kind"] == "local_svc":
        t_targets["local_services"].append({"name": tpl["name"], "port": tpl["port"], "path": tpl.get("path", "/")})
    else:
        t_targets["servers"].append({"name": tpl["name"], "host": "192.168.1.100", "port": tpl.get("port", 22)})

    xml_str = export_zabbix_xml(t_targets, {"rules": tpl.get("rules", {})})
    tpl_dir = os.path.join(cfg_dir, "templates")
    os.makedirs(tpl_dir, exist_ok=True)
    dest = os.path.join(tpl_dir, f"tpl_{tpl_id}.xml")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(xml_str)
    return dest


_GH_CACHE: dict[str, list[dict]] = {}


_FALLBACK_GITHUB_PATHS: dict[str, list[str]] = {
    "zabbix/zabbix": [
        "templates/os/linux/template_os_linux.yaml",
        "templates/os/windows_agent/template_os_windows_agent.yaml",
        "templates/app/docker/template_app_docker.yaml",
        "templates/app/nginx_http/template_app_nginx_http.yaml",
        "templates/app/apache_http/template_app_apache_http.yaml",
        "templates/db/postgresql/template_db_postgresql.yaml",
        "templates/db/mysql_agent/template_db_mysql_agent.yaml",
        "templates/db/redis/template_db_redis.yaml",
        "templates/cloud/aws_http/template_cloud_aws_http.yaml",
        "templates/cloud/azure_http/template_cloud_azure_http.yaml",
        "templates/cloud/gcp/template_cloud_gcp.yaml",
        "templates/net/generic_icmp/template_net_generic_icmp.yaml",
    ],
    "zabbix/community-templates": [
        "Operating_Systems/Linux/template_os_linux.yaml",
        "Virtualization/Docker/template_app_docker.yaml",
        "Databases/PostgreSQL/template_db_postgresql.yaml",
        "Web_Servers/Nginx/template_app_nginx.yaml",
    ],
}


def fetch_github_zabbix_templates(repo: str = "zabbix/zabbix", branch: str = "master") -> list[dict]:
    """Fetch Zabbix template paths via GitHub API with 24h JSON cache and zero-clone fallback."""
    import os
    import time
    import urllib.request

    cache_key = f"{repo}:{branch}"
    if cache_key in _GH_CACHE:
        return _GH_CACHE[cache_key]

    cache_dir = os.path.expanduser("~/.cache/sihiza-hud")
    os.makedirs(cache_dir, exist_ok=True)
    cache_file = os.path.join(cache_dir, f"gh_{repo.replace('/', '_')}_{branch}.json")
    if os.path.isfile(cache_file) and (time.time() - os.path.getmtime(cache_file)) < 86400:
        try:
            with open(cache_file, encoding="utf-8") as f:
                cached = json.load(f)
            if isinstance(cached, list) and cached:
                _GH_CACHE[cache_key] = cached
                return cached
        except Exception:
            pass

    paths: list[str] = []
    api_url = f"https://api.github.com/repos/{repo}/git/trees/{branch}?recursive=1"
    try:
        req = urllib.request.Request(
            api_url,
            headers={"User-Agent": "SihizaHUD/1.0", "Accept": "application/vnd.github+json"},
        )
        with urllib.request.urlopen(req, timeout=10) as r:
            data = json.loads(r.read().decode("utf-8"))
        paths = [n.get("path", "") for n in data.get("tree", []) if n.get("type") == "blob"]
    except Exception:
        paths = list(_FALLBACK_GITHUB_PATHS.get(repo, []))

    results: list[dict] = []
    for path in paths:
        if path.startswith(".") or not path.lower().endswith((".yaml", ".yml", ".xml", ".json")):
            continue
        if repo == "zabbix/zabbix" and not path.startswith("templates/"):
            continue
        if "/media/" in path:
            continue
        fname = os.path.basename(path)
        parts = path.split("/")
        cat = parts[1] if len(parts) > 2 else (parts[0] if len(parts) > 1 else "general")
        raw_url = f"https://raw.githubusercontent.com/{repo}/{branch}/{path}"
        results.append({"name": fname, "category": cat, "path": path, "raw_url": raw_url})

    if results:
        try:
            with open(cache_file, "w", encoding="utf-8") as f:
                json.dump(results, f)
        except Exception:
            pass
    _GH_CACHE[cache_key] = results
    return results


def download_template_to_dir(url: str, cfg_dir: str, filename: str = "") -> str:
    """Download a Zabbix XML/JSON/YAML template from URL into <cfg_dir>/templates/."""
    import os
    import urllib.request

    tpl_dir = os.path.join(cfg_dir, "templates")
    os.makedirs(tpl_dir, exist_ok=True)
    name = filename or os.path.basename(url.split("?")[0]) or "template.xml"
    if not name.lower().endswith((".xml", ".json", ".yaml", ".yml")):
        name += ".xml"
    dest = os.path.join(tpl_dir, name)
    req = urllib.request.Request(url, headers={"User-Agent": "SihizaHUD/1.0"})
    with urllib.request.urlopen(req, timeout=10) as r:
        data = r.read()
    with open(dest, "wb") as f:
        f.write(data)
    return dest
