#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="${HOME}/.local/bin"
ICON_DIR="${HOME}/.local/share/icons/hicolor/scalable/apps"
APP_DIR="${HOME}/.local/share/applications"
SYSTEMD_DIR="${HOME}/.config/systemd/user"
CFG_DIR="${HOME}/.config/sihiza-hud"

echo "Installing Sihiza HUD from: ${REPO_DIR}"

mkdir -p "${BIN_DIR}" "${ICON_DIR}" "${APP_DIR}" "${SYSTEMD_DIR}" "${CFG_DIR}"

# 1. Copy runtime files to ~/.local/share/sihiza-hud/app (works even if external drives are unmounted at boot)
APP_HOME="${HOME}/.local/share/sihiza-hud/app"
mkdir -p "${APP_HOME}"
rm -rf "${APP_HOME}/src" "${APP_HOME}/assets" "${APP_HOME}/examples"
cp -r "${REPO_DIR}/src" "${REPO_DIR}/assets" "${REPO_DIR}/examples" "${APP_HOME}/"
find "${APP_HOME}/src" -name "__pycache__" -type d -exec rm -rf {} +

# 2. Launcher script in ~/.local/bin/sihiza-hud
cat > "${BIN_DIR}/sihiza-hud" <<EOF
#!/usr/bin/env bash
export PYTHONPATH="${APP_HOME}/src\${PYTHONPATH:+:\$PYTHONPATH}"
exec python3 -m sihiza_hud "\$@"
EOF
chmod +x "${BIN_DIR}/sihiza-hud"

# 2. Vector icons (app & tray)
cp "${REPO_DIR}/assets/sihiza-hud.svg" "${ICON_DIR}/sihiza-hud.svg"
cp "${REPO_DIR}/assets/sihiza-hud-tray.svg" "${ICON_DIR}/sihiza-hud-tray.svg"
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
  gtk-update-icon-cache -f -t "${HOME}/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

# 3. Desktop entry
cat > "${APP_DIR}/sihiza-hud.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Sihiza HUD
Comment=Minimalist Linux Desktop & Cloud Monitor
Exec=${BIN_DIR}/sihiza-hud
Icon=sihiza-hud
Terminal=false
Categories=System;Monitor;Utility;
StartupNotify=false
EOF

# 4. Seed default targets.json only if missing
if [ ! -f "${CFG_DIR}/targets.json" ]; then
  cp "${REPO_DIR}/examples/targets.example.json" "${CFG_DIR}/targets.json"
  echo "Created default ${CFG_DIR}/targets.json"
fi

# 5. User systemd service
cat > "${SYSTEMD_DIR}/sihiza-hud.service" <<EOF
[Unit]
Description=Sihiza HUD Desktop & Cloud Monitor
After=graphical-session.target

[Service]
Type=simple
ExecStart=${BIN_DIR}/sihiza-hud
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
EOF

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user daemon-reload >/dev/null 2>&1 || true
  systemctl --user enable sihiza-hud.service >/dev/null 2>&1 || true
fi

echo "Done! Run 'sihiza-hud --check' or 'systemctl --user restart sihiza-hud.service'."
