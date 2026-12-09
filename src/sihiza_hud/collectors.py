import html
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import time
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone


def read_cpu_sample():
    with open("/proc/stat") as f:
        parts = [int(x) for x in f.readline().split()[1:8]]
    return parts[3] + parts[4], sum(parts)


def read_net_bytes():
    rx, tx = 0, 0
    with open("/proc/net/dev") as f:
        for line in f.readlines()[2:]:
            iface, data = line.split(":", 1)
            iface = iface.strip()
            if iface == "lo" or iface.startswith(("docker", "br-", "veth")):
                continue
            cols = data.split()
            rx += int(cols[0])
            tx += int(cols[8])
    return rx, tx


def fmt_rate(bps: float) -> str:
    if bps < 1024:
        return f"{bps:.0f} B/s"
    if bps < 1024 * 1024:
        return f"{bps / 1024:.0f} KB/s"
    return f"{bps / (1024 * 1024):.1f} MB/s"


def dir_size_mb(path: str) -> float:
    total = 0
    if not path or not os.path.isdir(path):
        return 0.0
    for root, _, files in os.walk(path):
        for fn in files:
            try:
                total += os.path.getsize(os.path.join(root, fn))
            except OSError:
                pass
    return total / (1024 * 1024)


def read_mem():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":", 1)
            info[k] = int(v.strip().split()[0])
    total_gb = info["MemTotal"] / 1024 / 1024
    avail_gb = info["MemAvailable"] / 1024 / 1024
    used_gb = total_gb - avail_gb
    pct = (used_gb / total_gb) * 100 if total_gb else 0
    return used_gb, avail_gb, total_gb, pct


_CACHED_TEMP_PATHS: list[str] | None = None
_SHARED_POOL = ThreadPoolExecutor(max_workers=4)


def _discover_sysfs_temp_paths() -> list[str]:
    paths: list[str] = []
    for base in ("/sys/class/hwmon", "/sys/class/thermal"):
        if not os.path.isdir(base):
            continue
        for entry in os.listdir(base):
            ep = os.path.join(base, entry)
            candidates = (
                [os.path.join(ep, "temp")]
                if base.endswith("thermal")
                else [os.path.join(ep, f) for f in os.listdir(ep) if f.startswith("temp") and f.endswith("_input")]
            )
            for tp in candidates:
                try:
                    with open(tp) as f:
                        val = float(f.read().strip())
                    c = val / 1000.0 if val > 1000 else val
                    if 15.0 < c < 115.0:
                        paths.append(tp)
                except Exception:
                    pass
    return paths


def read_cpu_temp():
    global _CACHED_TEMP_PATHS
    if _CACHED_TEMP_PATHS is None:
        _CACHED_TEMP_PATHS = _discover_sysfs_temp_paths()
    if _CACHED_TEMP_PATHS:
        temps = []
        for tp in _CACHED_TEMP_PATHS:
            try:
                with open(tp) as f:
                    val = float(f.read().strip())
                c = val / 1000.0 if val > 1000 else val
                if 15.0 < c < 115.0:
                    temps.append(c)
            except Exception:
                pass
        if temps:
            return max(temps)
    # Fallback to sensors -j only when sysfs has no valid readings
    try:
        r = subprocess.run(["sensors", "-j"], capture_output=True, text=True, timeout=1.5)
        if r.returncode == 0:
            data = json.loads(r.stdout)
            temps = []
            for vals in data.values():
                if not isinstance(vals, dict):
                    continue
                for k, v in vals.items():
                    if isinstance(v, dict) and any(tag in k.lower() for tag in ("package", "tctl", "core", "cpu")):
                        for sk, sv in v.items():
                            if sk.endswith("_input") and isinstance(sv, (int, float)) and 15 < sv < 115:
                                temps.append(float(sv))
            if temps:
                return max(temps)
    except Exception:
        pass
    return None


def read_gpu():
    if shutil.which("nvidia-smi"):
        try:
            r = subprocess.run(
                [
                    "nvidia-smi",
                    "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                timeout=2,
            )
            if r.returncode == 0 and r.stdout.strip():
                util, mu, mt, temp = [float(x.strip()) for x in r.stdout.strip().splitlines()[0].split(",")]
                return util, mu / 1024.0, mt / 1024.0, temp
        except Exception:
            pass
    return None


def read_gpu_info() -> dict | None:
    """Detect and read NVIDIA, AMD (amdgpu sysfs), or Intel/generic DRM GPUs."""
    nv = read_gpu()
    if nv:
        u, mu, mt, t = nv
        return {"vendor": "NVIDIA", "text": f"NVIDIA {u:.0f}% · {mu:.1f}/{mt:.1f}G ({t:.0f}°C)"}

    drm_dir = "/sys/class/drm"
    if not os.path.isdir(drm_dir):
        return None
    for card in sorted(os.listdir(drm_dir)):
        if not re.fullmatch(r"card\d+", card):
            continue
        dev_dir = os.path.join(drm_dir, card, "device")
        vendor_path = os.path.join(dev_dir, "vendor")
        if not os.path.isfile(vendor_path):
            continue
        try:
            with open(vendor_path) as f:
                vid = f.read().strip().lower()
        except OSError:
            continue

        # AMD GPU (0x1002)
        if vid == "0x1002":
            parts = []
            busy_p = os.path.join(dev_dir, "gpu_busy_percent")
            if os.path.isfile(busy_p):
                try:
                    parts.append(f"{open(busy_p).read().strip()}%")
                except OSError:
                    pass
            vu_p = os.path.join(dev_dir, "mem_info_vram_used")
            vt_p = os.path.join(dev_dir, "mem_info_vram_total")
            if os.path.isfile(vu_p) and os.path.isfile(vt_p):
                try:
                    vu = int(open(vu_p).read().strip()) / (1024**3)
                    vt = int(open(vt_p).read().strip()) / (1024**3)
                    parts.append(f"{vu:.1f}/{vt:.1f}G")
                except OSError:
                    pass
            hwmon_dir = os.path.join(dev_dir, "hwmon")
            if os.path.isdir(hwmon_dir):
                for hm in os.listdir(hwmon_dir):
                    tp = os.path.join(hwmon_dir, hm, "temp1_input")
                    if os.path.isfile(tp):
                        try:
                            tc = float(open(tp).read().strip()) / 1000.0
                            parts.append(f"({tc:.0f}°C)")
                            break
                        except OSError:
                            pass
            return {"vendor": "AMD", "text": "AMD " + (" · ".join(parts) if parts else "Active")}

        # Intel GPU (0x8086)
        if vid == "0x8086":
            freq_p = os.path.join(drm_dir, card, "gt_cur_freq_mhz")
            if os.path.isfile(freq_p):
                try:
                    mhz = open(freq_p).read().strip()
                    return {"vendor": "Intel", "text": f"Intel iGPU ({mhz} MHz)"}
                except OSError:
                    pass
            return {"vendor": "Intel", "text": "Intel iGPU (Active)"}

        # Other DRM GPU
        return {"vendor": vid, "text": f"GPU {vid} ({card})"}
    return None


def get_local_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("1.1.1.1", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "offline"


def disk_summary(path: str):
    if not path or not os.path.ismount(path):
        return None
    u = shutil.disk_usage(path)
    pct = (u.used / u.total) * 100 if u.total else 0
    return pct, u.free / (1024**3), u.total / (1024**3)


def check_http(url: str, timeout: float = 5.0):
    t0 = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "SihizaHUD/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ms = int((time.monotonic() - t0) * 1000)
            return True, r.status, ms, r.read(4096).decode(errors="ignore")
    except Exception as e:
        ms = int((time.monotonic() - t0) * 1000)
        return False, str(e)[:40], ms, ""


def inspect_ssl(host: str):
    try:
        ctx = ssl.create_default_context()
        with ctx.wrap_socket(socket.socket(), server_hostname=host) as s:
            s.settimeout(4)
            s.connect((host, 443))
            cert = s.getpeercert()
        exp = datetime.strptime(cert["notAfter"], "%b %d %H:%M:%S %Y %Z").replace(tzinfo=timezone.utc)
        days = (exp - datetime.now(timezone.utc)).days
        issuer = dict(x[0] for x in cert.get("issuer", ())).get("organizationName", "TLS")
        return {"days": days, "expires": exp.strftime("%Y-%m-%d"), "issuer": issuer}
    except Exception:
        return None


def inspect_network_ss():
    app_counts = Counter()
    app_dests = defaultdict(list)
    listening_local = set()
    listening_exposed = set()
    total_est = 0

    try:
        r = subprocess.run(["ss", "-tunp", "state", "established"], capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 5:
                continue
            total_est += 1
            peer = cols[4]
            proc_col = " ".join(cols[5:])
            m = re.search(r'"([^"]+)"', proc_col)
            proc = m.group(1) if m else "sys"
            app_counts[proc] += 1
            if len(app_dests[proc]) < 1 and peer not in app_dests[proc]:
                app_dests[proc].append(peer)
    except Exception:
        pass

    try:
        r = subprocess.run(["ss", "-tuln"], capture_output=True, text=True, timeout=2)
        for line in r.stdout.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 5:
                continue
            local_addr = cols[4]
            port = local_addr.rsplit(":", 1)[-1]
            if local_addr.startswith(("127.", "::1", "[::1]")):
                listening_local.add(port)
            else:
                listening_exposed.add(port)
    except Exception:
        pass

    # Fallback to /proc/net/tcp when ss is unavailable
    if not listening_local and not listening_exposed and os.path.isfile("/proc/net/tcp"):
        try:
            with open("/proc/net/tcp") as f:
                for line in f.readlines()[1:]:
                    cols = line.split()
                    if len(cols) < 4:
                        continue
                    state = cols[3]
                    if state == "0A":  # TCP_LISTEN
                        addr_hex, port_hex = cols[1].split(":")
                        port = str(int(port_hex, 16))
                        if addr_hex == "0100007F":
                            listening_local.add(port)
                        else:
                            listening_exposed.add(port)
                    elif state == "01":  # TCP_ESTABLISHED
                        total_est += 1
        except Exception:
            pass

    return total_est, app_counts.most_common(6), app_dests, sorted(listening_local), sorted(listening_exposed)


def check_service_active(name: str, user: bool = True) -> bool:
    cmd = ["systemctl"] + (["--user"] if user else []) + ["is-active", name]
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=2)
        return r.stdout.strip() == "active"
    except Exception:
        return False


def probe_aws_vps_ssh(aws_bin: str, region: str, instance_name: str, profile: str = ""):
    with tempfile.TemporaryDirectory() as tmpd:
        cmd = [
            aws_bin, "lightsail", "get-instance-access-details",
            "--region", region, "--instance-name", instance_name,
            "--protocol", "ssh", "--output", "json",
        ]
        if profile:
            cmd += ["--profile", profile]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        if r.returncode != 0:
            return None
        acc = json.loads(r.stdout)["accessDetails"]
        kpath = os.path.join(tmpd, "k")
        cpath = os.path.join(tmpd, "k-cert.pub")
        with open(kpath, "w") as f:
            f.write(acc["privateKey"])
        os.chmod(kpath, 0o600)
        with open(cpath, "w") as f:
            f.write(acc["certKey"])
        os.chmod(cpath, 0o600)

        remote_cmd = (
            "free -m | awk '/Mem:/{printf \"MEM %s %s\\n\",$3,$2} /Swap:/{printf \"SWP %s %s\\n\",$3,$2}'; "
            "df -BG / | awk 'NR==2{gsub(/G/,\"\"); printf \"DF %s %s %s %s\\n\",$3,$4,$2,$5}'; "
            "docker ps --format '{{.Names}}|{{.Status}}'"
        )
        sr = subprocess.run(
            [
                "ssh", "-i", kpath, "-o", f"CertificateFile={cpath}",
                "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
                "-o", "ConnectTimeout=6",
                f"{acc['username']}@{acc['ipAddress']}", remote_cmd,
            ],
            capture_output=True, text=True, timeout=12,
        )
        if sr.returncode != 0:
            return None

        res = {"containers": []}
        for line in sr.stdout.splitlines():
            if line.startswith("MEM "):
                _, u, t = line.split()
                res["mem_used"], res["mem_tot"] = int(u), int(t)
            elif line.startswith("SWP "):
                _, u, t = line.split()
                res["swp_used"], res["swp_tot"] = int(u), int(t)
            elif line.startswith("DF "):
                _, u, avail, tot, pct = line.split()
                res["df_used"], res["df_avail"], res["df_tot"], res["df_pct"] = u, avail, tot, pct
            elif "|" in line:
                name, st = line.split("|", 1)
                healthy = "healthy" in st.lower() or ("up " in st.lower() and "unhealthy" not in st.lower())
                res["containers"].append((name, healthy, st))
        return res


def read_listening_ports_fast() -> set[str]:
    """Read listening TCP/TCP6 ports directly from /proc/net/tcp* with zero subprocesses."""
    ports: set[str] = set()
    for p in ("/proc/net/tcp", "/proc/net/tcp6"):
        if not os.path.isfile(p):
            continue
        try:
            with open(p) as f:
                for line in f.readlines()[1:]:
                    cols = line.split()
                    if len(cols) >= 4 and cols[3] == "0A":  # TCP_LISTEN
                        ports.add(str(int(cols[1].split(":")[1], 16)))
        except Exception:
            pass
    return ports


def collect_cloud_concurrent(
    targets: dict,
    aws_cache: dict,
    force_aws: bool,
    last_aws_check: float,
    aws_interval_sec: int = 120,
):
    """Ejecuta probes HTTP/SSL en paralelo (ThreadPoolExecutor compartido) para máxima eficiencia."""
    web_items, health_items = [], []
    web_ok_cnt, web_tot_cnt = 0, 0
    hl_ok_cnt, hl_tot_cnt = 0, 0

    cloud_sites = targets.get("cloud", [])
    open_ports = read_listening_ports_fast()

    pool = _SHARED_POOL
    if True:
        web_futures = []
        ep_futures = []
        local_futures = []

        for site in cloud_sites:
            if not site.get("enabled", True):
                continue
            base = site["base_url"].rstrip("/")
            host = site.get("ssl_host") or base.replace("https://", "").replace("http://", "").split("/")[0]
            site_to = float(site.get("timeout", 8.0))
            f_ssl = pool.submit(inspect_ssl, host)
            f_http = pool.submit(check_http, base + "/", site_to)
            web_futures.append((site, host, f_ssl, f_http))

            for ep in site.get("endpoints", []):
                if ep["path"] == "/" or not ep.get("enabled", True):
                    continue
                ep_to = float(ep.get("timeout", site_to))
                ep_futures.append((site, ep, pool.submit(check_http, base + ep["path"], ep_to)))

        for svc in targets.get("local_services", []):
            if not svc.get("enabled", True):
                continue
            ps = str(svc["port"])
            svc_to = float(svc.get("timeout", 2.0))
            if ps in open_ports:
                local_futures.append((svc, ps, pool.submit(check_http, f"http://127.0.0.1:{ps}{svc['path']}", svc_to)))

        for site, host, f_ssl, f_http in web_futures:
            ssl_info = f_ssl.result()
            ok_home, st_home, ms_home, _ = f_http.result()
            web_tot_cnt += 1
            if ok_home:
                web_ok_cnt += 1
            details = [
                ("HTTP", f'<span foreground="#3fb950">● {st_home}</span> ({ms_home}ms)' if ok_home else f'<span foreground="#f85149">✕ {html.escape(str(st_home))}</span>', True)
            ]
            if ssl_info:
                d = ssl_info["days"]
                col = "#3fb950" if d > 20 else "#d29922"
                details.append(("SSL", f'<span foreground="{col}">{d}d</span> ({ssl_info["expires"]})', True))
                details.append(("TLS", ssl_info["issuer"], False))
            site_eps = []
            web_items.append((
                f"web:{host}",
                host,
                f"SSL {ssl_info['days']}d · {ms_home}ms" if ssl_info else f"{ms_home}ms",
                ok_home,
                details,
                {
                    "ssl_days": ssl_info["days"] if ssl_info else None,
                    "ms": ms_home,
                    "alert_enabled": site.get("alert_enabled", True),
                    "endpoints": site_eps,
                },
            ))

        web_by_host = {w[1]: w for w in web_items}
        for site, ep, f_ep in ep_futures:
            ok, st, ms, body = f_ep.result()
            host = site.get("ssl_host") or site["base_url"].rstrip("/").replace("https://", "").replace("http://", "").split("/")[0]
            sub_details = []
            if ok:
                try:
                    j = json.loads(body)
                    if isinstance(j, dict):
                        for k, v in j.items():
                            if isinstance(v, bool):
                                val = '<span foreground="#3fb950">● True</span>' if v else '<span foreground="#f85149">✕ False</span>'
                                sub_details.append((k, val, True))
                            elif v not in (None, ""):
                                sub_details.append((k, str(v)[:48], False))
                except Exception:
                    sub_details.append(("HTTP", f"OK {st}", False))
            else:
                sub_details.append(("Error", str(st), False))

            parent_web = web_by_host.get(host)
            if parent_web is not None:
                ep_dot = '<span foreground="#3fb950">●</span>' if ok else '<span foreground="#f85149">✕</span>'
                parent_web[4].append((f"{ep['label']}", f"{ep_dot} {ms}ms", True))
                for dk, dv, dmarkup in sub_details[:5]:
                    parent_web[4].append((f"  {dk}", dv, dmarkup))
                parent_web[5]["endpoints"].append({
                    "label": ep["label"],
                    "ok": ok,
                    "ms": ms,
                    "alert_enabled": ep.get("alert_enabled", True),
                })
            else:
                hl_tot_cnt += 1
                if ok:
                    hl_ok_cnt += 1
                health_items.append((
                    f"ep:{site['id']}:{ep['path']}",
                    f"{site['name']} {ep['label']}",
                    f"{ms}ms",
                    ok,
                    sub_details,
                    {"ms": ms, "alert_enabled": ep.get("alert_enabled", True)},
                ))

        for svc, ps, f_loc in local_futures:
            hl_tot_cnt += 1
            ok, st, ms, body = f_loc.result()
            if ok:
                hl_ok_cnt += 1
            details = [("Port", f"127.0.0.1:{ps}", False)]
            if ok:
                try:
                    j = json.loads(body)
                    if isinstance(j, dict):
                        for k, v in list(j.items())[:8]:
                            details.append((k, str(v)[:40], False))
                except Exception:
                    details.append(("Status", f"HTTP {st}", False))
            health_items.append((
                f"local:{ps}",
                f"{svc['name']} :{ps}",
                f"{ms}ms",
                ok,
                details,
                {"ms": ms, "alert_enabled": svc.get("alert_enabled", True)},
            ))

    # AWS Lightsail (cached)
    aws_cfg = targets.get("aws", {})
    now = time.monotonic()
    aws_bin = shutil.which("aws") or os.path.expanduser("~/.local/bin/aws")
    if aws_cfg.get("enabled") and aws_cfg.get("instance_name") and os.path.exists(aws_bin):
        if force_aws or (now - last_aws_check > aws_interval_sec):
            last_aws_check = now
            reg = aws_cfg.get("region", "us-east-1")
            inst = aws_cfg["instance_name"]
            prof = aws_cfg.get("profile", "")
            prof_args = ["--profile", prof] if prof else []
            try:
                r = subprocess.run(
                    [
                        aws_bin, "lightsail", "get-instance",
                        "--region", reg, "--instance-name", inst,
                        "--query", "instance.[state.name,publicIpAddress,addOns[0].status,addOns[0].snapshotTimeOfDay]",
                        "--output", "json",
                    ] + prof_args,
                    capture_output=True, text=True, timeout=12,
                )
                if r.returncode == 0:
                    st, ip, snap_st, snap_hr = json.loads(r.stdout)
                    aws_cache["inst"] = (st, ip)
                    aws_cache["snap"] = f"{snap_st or 'off'} ({snap_hr or '--'} UTC)"
                    aws_cache["auth_ok"] = True
                    aws_cache.pop("error", None)
                    t_end = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    t_start = datetime.fromtimestamp(time.time() - 7200, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
                    try:
                        rm = subprocess.run(
                            [
                                aws_bin, "lightsail", "get-instance-metric-data",
                                "--region", reg, "--instance-name", inst,
                                "--metric-name", "CPUUtilization", "--period", "3600",
                                "--start-time", t_start, "--end-time", t_end,
                                "--unit", "Percent", "--statistics", "Average", "Maximum",
                                "--query", "metricData[-1].[average,maximum]", "--output", "json",
                            ] + prof_args,
                            capture_output=True, text=True, timeout=12,
                        )
                        if rm.returncode == 0 and rm.stdout.strip() != "null":
                            aws_cache["cpu"] = json.loads(rm.stdout)
                    except Exception:
                        pass
                    try:
                        vps = probe_aws_vps_ssh(aws_bin, reg, inst, profile=prof)
                        if vps:
                            aws_cache["vps"] = vps
                    except Exception:
                        pass
                else:
                    aws_cache["auth_ok"] = False
                    aws_cache["error"] = (r.stderr or "AWS error").strip()[:60]
            except Exception as exc:
                aws_cache["auth_ok"] = False
                aws_cache["error"] = str(exc)[:60]

    # Generic SSH / Multi-Cloud servers (Azure, GCP, VPS, On-Prem)
    extra_servers = aws_cache.get("servers", [])
    if force_aws or (now - last_aws_check > aws_interval_sec) or not extra_servers:
        probed_servers = []
        for srv in targets.get("servers", []):
            if not srv.get("enabled", True):
                continue
            prov = srv.get("provider", "ssh")
            name = srv.get("name", srv.get("host", "Server"))
            if prov == "aws_lightsail" and os.path.exists(aws_bin) and srv.get("instance_name"):
                vps = probe_aws_vps_ssh(aws_bin, srv.get("region", "us-east-1"), srv["instance_name"])
                probed_servers.append({
                    "name": name,
                    "provider": prov,
                    "host": srv.get("instance_name"),
                    "ok": vps is not None,
                    "vps": vps or {},
                    "alert_enabled": srv.get("alert_enabled", True),
                    "alert_rule": srv.get("alert_rule", {}),
                })
            else:
                vps = probe_generic_ssh(
                    srv.get("host", ""),
                    user=srv.get("ssh_user", "ubuntu"),
                    key_path=srv.get("ssh_key", ""),
                    port=int(srv.get("port", 22)),
                )
                probed_servers.append({
                    "name": name,
                    "provider": prov,
                    "host": srv.get("host", ""),
                    "ok": vps is not None,
                    "vps": vps or {},
                    "alert_enabled": srv.get("alert_enabled", True),
                    "alert_rule": srv.get("alert_rule", {}),
                })
        aws_cache["servers"] = probed_servers

    connectivity = probe_connectivity(targets)

    return {
        "web_items": web_items,
        "web_ok": web_ok_cnt,
        "web_tot": web_tot_cnt,
        "health_items": health_items,
        "hl_ok": hl_ok_cnt,
        "hl_tot": hl_tot_cnt,
        "aws": dict(aws_cache),
        "servers": aws_cache.get("servers", []),
        "connectivity": connectivity,
        "last_aws_check": last_aws_check,
        "collected_at": time.monotonic(),
    }


def _read_wifi_map() -> dict[str, dict]:
    """Read Wi-Fi signal strength (dBm & %) per interface from /proc/net/wireless."""
    p = "/proc/net/wireless"
    out: dict[str, dict] = {}
    if not os.path.isfile(p):
        return out
    try:
        with open(p) as f:
            lines = f.readlines()[2:]
        for line in lines:
            if ":" not in line:
                continue
            iface, rest = line.split(":", 1)
            cols = rest.split()
            if len(cols) < 3:
                continue
            qual = float(cols[1].rstrip("."))
            level = float(cols[2].rstrip("."))
            if level > 0:
                level -= 256.0
            pct = max(0, min(100, int(round((qual / 70.0) * 100)))) if qual <= 70 else int(min(100, qual))
            iname = iface.strip()
            out[iname] = {"iface": iname, "pct": pct, "dbm": level}
    except Exception:
        pass
    return out


def read_wifi_status() -> dict | None:
    """Read primary Wi-Fi signal strength (dBm & %) directly from /proc/net/wireless."""
    wmap = _read_wifi_map()
    return next(iter(wmap.values()), None)


def get_default_route_info() -> tuple[str | None, str | None]:
    """Return (iface, gateway_ip) for the lowest-metric default IPv4 route in /proc/net/route."""
    p = "/proc/net/route"
    if not os.path.isfile(p):
        return None, None
    best: tuple[int, str, str] | None = None
    try:
        with open(p) as f:
            for line in f.readlines()[1:]:
                cols = line.split()
                if len(cols) >= 7 and cols[1] == "00000000":
                    hx = int(cols[2], 16)
                    gw = ".".join(str((hx >> (8 * i)) & 0xFF) for i in range(4))
                    metric = int(cols[6]) if cols[6].isdigit() else 0
                    if best is None or metric < best[0]:
                        best = (metric, cols[0], gw)
    except Exception:
        pass
    return (best[1], best[2]) if best else (None, None)


def get_default_gateway() -> str | None:
    """Read default IPv4 gateway from /proc/net/route."""
    _, gw = get_default_route_info()
    return gw


def detect_link_info(iface: str | None) -> dict:
    """Detect whether the active interface is Wi-Fi, wired Ethernet, or disconnected."""
    if not iface:
        return {"type": "none", "iface": None, "carrier": False, "speed_mbps": None, "wifi": None}

    sys_dir = f"/sys/class/net/{iface}"
    carrier = True
    try:
        with open(os.path.join(sys_dir, "carrier")) as f:
            carrier = f.read().strip() == "1"
    except Exception:
        pass

    wmap = _read_wifi_map()
    is_wifi = os.path.isdir(os.path.join(sys_dir, "wireless")) or (iface in wmap)
    if is_wifi:
        return {
            "type": "wifi",
            "iface": iface,
            "carrier": carrier,
            "speed_mbps": None,
            "wifi": wmap.get(iface),
        }

    speed_mbps: int | None = None
    try:
        with open(os.path.join(sys_dir, "speed")) as f:
            sp = int(f.read().strip())
            if sp > 0:
                speed_mbps = sp
    except Exception:
        pass

    return {
        "type": "ethernet",
        "iface": iface,
        "carrier": carrier,
        "speed_mbps": speed_mbps,
        "wifi": None,
    }


def get_system_dns_servers() -> list[str]:
    """Read configured DNS servers from systemd-resolved or /etc/resolv.conf."""
    candidates = ("/run/systemd/resolve/resolv.conf", "/etc/resolv.conf")
    non_loopback: list[str] = []
    fallback: list[str] = []
    for path in candidates:
        if not os.path.isfile(path):
            continue
        try:
            with open(path) as f:
                for line in f:
                    parts = line.strip().split()
                    if len(parts) >= 2 and parts[0] == "nameserver":
                        ip = parts[1].split("%")[0]
                        if ip in ("127.0.0.53", "127.0.0.1", "::1"):
                            if ip not in fallback:
                                fallback.append(ip)
                        elif ip not in non_loopback:
                            non_loopback.append(ip)
            if non_loopback:
                return non_loopback[:3]
        except Exception:
            continue
    return fallback[:2]


def _tcp_ping_ms(host: str, port: int, timeout: float = 1.2) -> int | None:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return max(1, int((time.monotonic() - t0) * 1000))
    except OSError as e:
        # ConnectionRefusedError (e.g. router port closed) still proves host is reachable!
        if e.errno in (111,):
            return max(1, int((time.monotonic() - t0) * 1000))
        return None
    except Exception:
        return None


def probe_connectivity(targets: dict) -> dict:
    """Probe active link (Wi-Fi/Ethernet), gateway, system DNS, backup DNS/ISP IPs, and resolution."""
    cfg = targets.get("connectivity") or {}
    if not cfg.get("enabled", True):
        return {"enabled": False}

    iface, gw_ip = get_default_route_info()
    link = detect_link_info(iface)
    link_ok = bool(iface) and bool(link.get("carrier", True))
    wifi = link.get("wifi") if cfg.get("check_wifi", True) else None

    probe_to = float(cfg.get("timeout_sec", 2.0))
    gw_ms = _tcp_ping_ms(gw_ip, 80, timeout=min(1.5, probe_to)) if (gw_ip and link_ok) else None
    gw_ok = (gw_ms is not None) if (gw_ip and link_ok) else link_ok

    use_sys_dns = cfg.get("use_system_dns", True)
    system_dns = get_system_dns_servers() if use_sys_dns else []
    backup_probes = cfg.get("dns_probes") or ["1.1.1.1", "8.8.8.8"]

    all_ips: list[str] = []
    for ip in [*system_dns, *backup_probes]:
        if ip and ip not in all_ips:
            all_ips.append(ip)

    probe_results: dict[str, int | None] = {}
    if link_ok and all_ips:
        futs = {ip: _SHARED_POOL.submit(_tcp_ping_ms, ip, 53, probe_to) for ip in all_ips}
        for ip, fut in futs.items():
            probe_results[ip] = fut.result()
    else:
        for ip in all_ips:
            probe_results[ip] = None

    sys_lat = [probe_results[ip] for ip in system_dns if probe_results.get(ip) is not None]
    bak_lat = [probe_results[ip] for ip in backup_probes if probe_results.get(ip) is not None]
    ok_latencies = [ms for ms in probe_results.values() if ms is not None]

    system_dns_ok = (len(sys_lat) > 0) if system_dns else True
    system_dns_ms = min(sys_lat) if sys_lat else None
    backup_ok = (len(bak_lat) > 0) if backup_probes else True
    internet_ok = link_ok and (len(ok_latencies) > 0)
    isp_ms = min(ok_latencies) if ok_latencies else None

    dns_domain = cfg.get("dns_test_domain") or "cloudflare.com"
    dns_ok = False
    dns_ms = None
    if internet_ok:
        t0 = time.monotonic()
        try:
            socket.getaddrinfo(dns_domain, 443)
            dns_ms = max(1, int((time.monotonic() - t0) * 1000))
            dns_ok = True
        except Exception:
            dns_ok = False

    return {
        "enabled": True,
        "link": link,
        "link_ok": link_ok,
        "wifi": wifi,
        "gateway_ip": gw_ip,
        "gateway_ok": gw_ok,
        "gateway_ms": gw_ms,
        "system_dns": system_dns,
        "system_dns_ok": system_dns_ok,
        "system_dns_ms": system_dns_ms,
        "backup_probes": {ip: probe_results.get(ip) for ip in backup_probes},
        "backup_ok": backup_ok,
        "probes": probe_results,
        "internet_ok": internet_ok,
        "isp_ms": isp_ms,
        "dns_domain": dns_domain,
        "dns_ok": dns_ok,
        "dns_ms": dns_ms,
    }


def probe_generic_ssh(host: str, user: str = "ubuntu", key_path: str = "", port: int = 22):
    """Probe any Linux VPS/server (Azure, GCP, DigitalOcean, Hetzner, on-prem) via SSH."""
    if not host:
        return None
    remote_cmd = (
        "free -m | awk '/Mem:/{printf \"MEM %s %s\\n\",$3,$2}'; "
        "df -BG / | awk 'NR==2{gsub(/G/,\"\"); printf \"DF %s %s %s %s\\n\",$3,$4,$2,$5}'; "
        "uptime -p 2>/dev/null || uptime; "
        "docker ps --format '{{.Names}}|{{.Status}}' 2>/dev/null || true"
    )
    cmd = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=no", "-o", "ConnectTimeout=5", "-p", str(port)]
    if key_path:
        cmd += ["-i", os.path.expanduser(key_path)]
    cmd += [f"{user}@{host}", remote_cmd]
    try:
        sr = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if sr.returncode != 0:
            return None
        res = {"containers": [], "uptime": "-"}
        for line in sr.stdout.splitlines():
            if line.startswith("MEM "):
                _, u, t = line.split()
                res["mem_used"], res["mem_tot"] = int(u), int(t)
            elif line.startswith("DF "):
                _, u, avail, tot, pct = line.split()
                res["df_used"], res["df_avail"], res["df_tot"], res["df_pct"] = u, avail, tot, pct
            elif line.startswith("up "):
                res["uptime"] = line.strip()
            elif "|" in line:
                name, st = line.split("|", 1)
                healthy = "healthy" in st.lower() or ("up " in st.lower() and "unhealthy" not in st.lower())
                res["containers"].append((name, healthy, st))
        return res
    except Exception:
        return None


def discover_local_services_and_disks() -> dict:
    """Discover listening local TCP ports (with process names) and mounted disks."""
    services = []
    seen_ports = set()
    try:
        r = subprocess.run(["ss", "-tulnp"], capture_output=True, text=True, timeout=3)
        for line in r.stdout.splitlines()[1:]:
            cols = line.split()
            if len(cols) < 5:
                continue
            local_addr = cols[4]
            port_str = local_addr.rsplit(":", 1)[-1]
            if not port_str.isdigit():
                continue
            port = int(port_str)
            if port in seen_ports or port < 80 or port == 53:
                continue
            seen_ports.add(port)
            proc_col = " ".join(cols[5:])
            m = re.search(r'"([^"]+)"', proc_col)
            proc = m.group(1) if m else f"svc-{port}"
            services.append({"name": f"{proc} :{port}", "port": port, "path": "/", "process": proc})
    except Exception:
        pass

    disks = []
    try:
        with open("/proc/mounts") as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                dev, mnt, fstype = parts[0], parts[1], parts[2]
                if not dev.startswith("/dev/") or fstype in ("squashfs", "tmpfs", "devtmpfs"):
                    continue
                if mnt.startswith(("/boot", "/snap", "/var/snap")):
                    continue
                label = "NVMe /" if mnt == "/" else os.path.basename(mnt) or mnt
                disks.append({"label": label, "path": mnt, "fstype": fstype})
    except Exception:
        pass

    return {"services": sorted(services, key=lambda x: x["port"]), "disks": disks}


def discover_host_items(host_kind: str, host_cfg: dict) -> list[dict]:
    """Discover monitorable items for a specific host (web endpoints, local disks/ports, or remote containers)."""
    found: list[dict] = []
    if host_kind == "web":
        base = host_cfg.get("base_url", "").rstrip("/")
        if not base:
            return found
        existing = {e.get("path") for e in host_cfg.get("endpoints", [])}
        common_paths = [
            ("/health", "/health"),
            ("/api/health", "/api/health"),
            ("/api/v1/health", "/api/v1/health"),
            ("/api/v1/app/version", "/api/v1/app/version"),
            ("/status", "/status"),
        ]
        with ThreadPoolExecutor(max_workers=5) as pool:
            futs = [(p, lbl, pool.submit(check_http, base + p, 3.0)) for p, lbl in common_paths if p not in existing]
            for p, lbl, f in futs:
                ok, code, ms, _ = f.result()
                if ok:
                    found.append({"kind": "endpoint", "label": lbl, "path": p, "detail": f"HTTP {code} ({ms}ms)"})
    elif host_kind == "host_local":
        loc = discover_local_services_and_disks()
        for d in loc.get("disks", []):
            found.append({"kind": "disk", "label": d["label"], "path": d["path"], "detail": d["fstype"]})
        for s in loc.get("services", []):
            found.append({"kind": "local_svc", "label": s["name"], "port": s["port"], "path": "/", "detail": f"TCP :{s['port']}"})
    elif host_kind == "srv":
        vps = probe_generic_ssh(
            host_cfg.get("host", ""),
            user=host_cfg.get("ssh_user", "ubuntu"),
            key_path=host_cfg.get("ssh_key", ""),
            port=int(host_cfg.get("port", 22)),
        )
        if vps:
            found.append({"kind": "metric", "label": "RAM", "detail": f"{vps.get('mem_used', '?')}/{vps.get('mem_tot', '?')} MB"})
            found.append({"kind": "metric", "label": "Disk /", "detail": f"{vps.get('df_pct', '?')}"})
            for cname, healthy, cst in vps.get("containers", []):
                found.append({"kind": "container", "label": f"Docker: {cname}", "detail": cst})
    return found


def system_diagnostics() -> list[tuple[str, bool, str]]:
    import gi
    checks = []
    for name, mod in (("GtkLayerShell", "0.1"), ("AyatanaAppIndicator3", "0.1")):
        try:
            gi.require_version(name, mod)
            checks.append((name, True, "OK"))
        except Exception:
            checks.append((name, False, "Missing"))
    try:
        from gi.repository import Gio
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        res = bus.call_sync(
            "org.freedesktop.Notifications",
            "/org/freedesktop/Notifications",
            "org.freedesktop.Notifications",
            "GetServerInformation",
            None,
            None,
            Gio.DBusCallFlags.NONE,
            1000,
            None,
        )
        srv_name = res.unpack()[0] if res else "D-Bus"
        checks.append(("D-Bus Notifications", True, f"Native ({srv_name})"))
    except Exception:
        checks.append(("D-Bus Notifications", False, "Unavailable"))

    for bin_name in ("nvidia-smi", "sensors", "ss", "aws", "rclone", "gitleaks"):
        path = shutil.which(bin_name) or os.path.expanduser(f"~/.local/bin/{bin_name}")
        ok = os.path.exists(path)
        checks.append((bin_name, ok, path if ok else "Not found"))
    return checks
