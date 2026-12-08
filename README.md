# Sihiza HUD v1.0.0

Minimalist, customizable Linux desktop & cloud infrastructure HUD built with **GTK 3**, **Wayland LayerShell** (`gtk-layer-shell`), and **System Tray** (`AyatanaAppIndicator3`).

## Features

- **Unified & Split View Modes**: Run everything in a single scrollable HUD window, or split each category (`Local`, `AWS Cloud`, `Websites`, `Health Endpoints`, `Security`, `Alerts`) into independent draggable windows.
- **Wayland LayerShell & X11 Support**: Pin to the desktop wallpaper layer (`desktop`) or float above windows (`top`). Drag via the header bar or position with exact X/Y sliders and 4-corner presets.
- **System Tray & Visual Preferences (`⚙`)**: Change accent color, glass opacity, width, enabled cards, refresh interval, and manage targets without editing JSON manually.
- **Configurable Multi-Severity Alerts**: 4 severity levels (`ok`, `warning`, `high`, `disaster`) with configurable thresholds, consecutive-sample hysteresis (anti-false-alarm), per-item enable/alert toggles, gentle audio chimes, cooldown, desktop notifications with soft severity icons, and in-HUD `Ack` button.
- **Root-Cause Connectivity Decision Tree**: Zero-dependency detection of active link (Wi-Fi vs. wired Ethernet), router/gateway, system DNS vs. Cloudflare/Google (`1.1.1.1`, `8.8.8.8`), and ISP latency — suppressing false external alerts when local connectivity fails.
- **Accumulable Zabbix-Compatible Templates**: Import/export Zabbix XML/JSON/YAML templates with configurable per-item timeouts, built-in presets, and per-host accumulable template stacking.
- **Tunable Performance Profiles**: Live-switchable `Eco`, `Balanced`, `Turbo`, and `Custom` polling presets with idle/hidden UI throttling and lazy-loaded configuration dialogs.
- **Multi-language (`i18n`)**: Live switching between English (`en`) and Spanish (`es`).
- **Low-overhead Collectors**: Direct `/proc` and `/sys` reads, shared `ThreadPoolExecutor` HTTP/SSL probes, and cached SSH/AWS metrics.

## System Dependencies (Debian / Ubuntu / Pop!_OS)

```bash
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 gir1.2-ayatanaappindicator3-0.1 libnotify-bin
```

## Installation

```bash
./install.sh
sihiza-hud --check
systemctl --user restart sihiza-hud.service
```

## CLI Usage

```bash
sihiza-hud --version
sihiza-hud --help
sihiza-hud --check
sihiza-hud --mode split
sihiza-hud --settings
sihiza-hud --config /path/to/config
```

## Configuration

User configuration lives in `~/.config/sihiza-hud/`:
- `ui.json` — mode, layer, language, accent color, opacity, window positions
- `targets.json` — websites, health endpoints, local services, disks, AWS VPS (see `examples/targets.example.json`)
- `alerts.json` — Zabbix-style thresholds, cooldown, desktop notifications

## Support the Project / Apoya el proyecto

**English:**  
I build open, lightweight tools like **Sihiza HUD** to give developers and sysadmins simple, telemetry-free utilities for everyday work. I am building this independent path while working hard to pay off personal debts and achieve stability for my family. If this tool saves you time or helps you monitor your systems with peace of mind, any contribution — no matter how small — directly supports ongoing maintenance and future open-source tools.

- **☕ Coffee ($3–$5):** A great boost to keep improving the project.
- **🛠 Supporter ($10–$15/mo):** Ongoing support + priority review of template/integration ideas.
- **🚀 Sponsor ($30+/mo):** Name/company mention in the README and priority setup support.

**Español:**  
Desarrollo herramientas abiertas y ligeras como **Sihiza HUD** para aportar software sencillo, útil y sin telemetría para el día a día. Estoy construyendo este camino independiente mientras trabajo para saldar deudas personales y alcanzar tranquilidad para mi familia. Si esta herramienta te ahorra tiempo o te ayuda a monitorear tus equipos, cualquier aporte —por pequeño que sea— me ayuda directamente a mantenerla viva y crear más utilidades para la comunidad.

Use the **♡ Sponsor** button at the top of the repository to support the project.

## License

MIT — see [LICENSE](LICENSE).
