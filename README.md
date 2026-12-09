<p align="center">
  <img src="assets/banner.svg" alt="Sihiza HUD Banner" width="100%"/>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-1.0.0-1B75BC?style=for-the-badge" alt="Version"/>
  <img src="https://img.shields.io/badge/Linux-GTK3%20%7C%20Wayland%20%7C%20X11-0B2C5D?style=for-the-badge&logo=linux&logoColor=white" alt="Linux"/>
  <img src="https://img.shields.io/badge/Python-3.10%2B-1B75BC?style=for-the-badge&logo=python&logoColor=white" alt="Python"/>
  <img src="https://img.shields.io/badge/License-MIT-38BDF8?style=for-the-badge" alt="License"/>
</p>

<p align="center">
  <strong>Telemetry-free, lightweight Linux desktop, network, and cloud infrastructure HUD.</strong><br/>
  Built with GTK 3, Wayland LayerShell, and direct kernel probes (~45 MB PSS).
</p>

---

## Why Sihiza HUD?

Most monitoring tools are either heavy browser dashboards or terminal-only utilities. **Sihiza HUD** lives quietly on your desktop wallpaper or system tray, giving you instant visibility into your local workstation, Wi-Fi/Ethernet & ISP health, websites, Docker containers, and remote SSH/AWS servers — **without telemetry, heavy runtimes, or false-alarm spam**.

## Product Demo (EN / ES)

https://github.com/user-attachments/assets/de29697e-d503-47d5-a9ad-2d864185964e


<img width="1920" height="1074" alt="image" src="https://github.com/user-attachments/assets/6b2fc8fc-7f09-4a81-b2c4-723e341dc2c2" />

<img width="404" height="795" alt="image" src="https://github.com/user-attachments/assets/90f3bcee-f906-4c1c-8c05-b1afe77e9268" />

<img width="764" height="651" alt="image" src="https://github.com/user-attachments/assets/dc6f0db3-79fb-4b31-a8d2-4c80b0c4cf67" />

<img width="764" height="651" alt="image" src="https://github.com/user-attachments/assets/dbc53391-3a81-4006-88fc-cad0d7faa29a" />

<img width="764" height="651" alt="image" src="https://github.com/user-attachments/assets/a76694ca-e23a-4524-9dd7-a5a20d0c744c" />

<img width="402" height="236" alt="image" src="https://github.com/user-attachments/assets/87efd2de-149f-422a-a909-d243bc814ac7" />


---

## Features

- **Unified & Split View Modes**: Run everything in one scrollable glass HUD, or split each category (`Local`, `AWS Cloud`, `Websites`, `Health Endpoints`, `Security`, `Alerts`) into independent draggable windows.
- **Wayland LayerShell & X11 Support**: Pin to the desktop wallpaper layer (`desktop`) or float above windows (`top`). Drag via the header bar or position with exact X/Y sliders and 4-corner presets.
- **Root-Cause Connectivity Decision Tree**: Zero-dependency detection of active link (**Wi-Fi** vs. **Wired Ethernet**), router/gateway, **system DNS** vs. **Cloudflare/Google (`1.1.1.1`, `8.8.8.8`)**, and ISP latency — suppressing false external alerts when local connectivity drops.
- **Anti-False-Alarm Hysteresis & Configurable Timeouts**: Consecutive-sample confirmation (`confirm_samples`), per-item/template configurable timeouts, cooldown, gentle audio chimes, soft severity notification icons, and in-HUD `Ack`.
- **Accumulable Zabbix-Compatible Templates**: Import/export Zabbix XML/JSON/YAML templates, stack multiple templates per host while keeping the base template intact, and toggle `Active` / `Alert` per item.
- **Tunable Performance Profiles**: Live-switchable **Eco**, **Balanced**, **Turbo**, and **Custom** presets with hidden-window UI throttling and lazy-loaded dialogs.
- **Multi-language (`i18n`)**: Live switching between English (`en`) and Spanish (`es`).

---

## Installation

### 1. One-Line Install (Debian / Ubuntu / Pop!_OS / Mint)
```bash
curl -fsSL https://raw.githubusercontent.com/sihizatech-oss/sihiza-hud/main/scripts/install-online.sh | bash
```

### 2. `.deb` Package (Debian / Ubuntu / Pop!_OS)
Download `sihiza-hud_1.0.0_all.deb` from [Releases](https://github.com/sihizatech-oss/sihiza-hud/releases) (or build it with `./scripts/build-deb.sh`):
```bash
sudo apt install ./dist/sihiza-hud_1.0.0_all.deb
systemctl --user enable --now sihiza-hud.service
```

### 3. AppImage
Build or download the AppImage:
```bash
./scripts/build-appimage.sh
chmod +x dist/SihizaHUD-1.0.0-*.AppImage
./dist/SihizaHUD-1.0.0-*.AppImage
```

### 4. From Source
```bash
sudo apt install python3-gi gir1.2-gtk-3.0 gir1.2-gtklayershell-0.1 gir1.2-ayatanaappindicator3-0.1 libnotify-bin
git clone https://github.com/sihizatech-oss/sihiza-hud.git
cd sihiza-hud
./install.sh
systemctl --user restart sihiza-hud.service
```

---

## CLI Usage

```bash
sihiza-hud --version
sihiza-hud --help
sihiza-hud --check
sihiza-hud --mode split
sihiza-hud --settings
sihiza-hud --config /path/to/config
```

---

## Configuration

User configuration lives in `~/.config/sihiza-hud/`:
- `ui.json` — mode, layer, language, accent color, opacity, window positions, performance profile
- `targets.json` — connectivity, websites, health endpoints, local services, disks, SSH/AWS servers (see [`examples/targets.example.json`](examples/targets.example.json))
- `alerts.json` — Zabbix-style thresholds, consecutive confirmations (`confirm_samples`), cooldown, notifications
- `templates/` — downloaded or custom Zabbix XML/JSON/YAML templates

---

## Support the Project / Apoya el proyecto

**English:**  
I build open, lightweight tools like **Sihiza HUD** to give developers and sysadmins simple, telemetry-free utilities for everyday work. I am building this independent path while working hard to pay off personal debts and achieve stability for my family. If this tool saves you time or helps you monitor your systems with peace of mind, any contribution — no matter how small — directly supports ongoing maintenance and future open-source tools.

- **☕ Coffee ($3–$5):** A great boost to keep improving the project.
- **🛠 Supporter ($10–$15/mo):** Ongoing support + priority review of template/integration ideas.
- **🚀 Sponsor ($30+/mo):** Name/company mention in the README and priority setup support.

**Español:**  
Desarrollo herramientas abiertas y ligeras como **Sihiza HUD** para aportar software sencillo, útil y sin telemetría para el día a día. Estoy construyendo este camino independiente mientras trabajo para saldar deudas personales y alcanzar tranquilidad para mi familia. Si esta herramienta te ahorra tiempo o te ayuda a monitorear tus equipos, cualquier aporte —por pequeño que sea— me ayuda directamente a mantenerla viva y crear más utilidades para la comunidad.

Use the **♡ Sponsor** button at the top of the repository to support the project, or directly via:
- **Ko-fi:** [ko-fi.com/sihiza](https://ko-fi.com/sihiza)
- **PayPal:** [paypal.me/paypaluyo](https://paypal.me/paypaluyo)

---

## License

MIT — see [LICENSE](LICENSE).
