#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="1.0.0"
PKG_NAME="sihiza-hud"
BUILD_ROOT="${ROOT_DIR}/dist/${PKG_NAME}_${VERSION}_all"

rm -rf "${BUILD_ROOT}"
mkdir -p \
  "${BUILD_ROOT}/DEBIAN" \
  "${BUILD_ROOT}/usr/bin" \
  "${BUILD_ROOT}/usr/lib/sihiza-hud" \
  "${BUILD_ROOT}/usr/lib/systemd/user" \
  "${BUILD_ROOT}/usr/share/applications" \
  "${BUILD_ROOT}/usr/share/icons/hicolor/scalable/apps"

cp -r "${ROOT_DIR}/src" "${BUILD_ROOT}/usr/lib/sihiza-hud/"
find "${BUILD_ROOT}/usr/lib/sihiza-hud/src" -name "__pycache__" -type d -exec rm -rf {} +
cp -r "${ROOT_DIR}/assets" "${BUILD_ROOT}/usr/lib/sihiza-hud/"
cp -r "${ROOT_DIR}/examples" "${BUILD_ROOT}/usr/lib/sihiza-hud/"

cp "${ROOT_DIR}/assets/sihiza-hud.svg" "${BUILD_ROOT}/usr/share/icons/hicolor/scalable/apps/sihiza-hud.svg"
cp "${ROOT_DIR}/assets/sihiza-hud-tray.svg" "${BUILD_ROOT}/usr/share/icons/hicolor/scalable/apps/sihiza-hud-tray.svg"

cat > "${BUILD_ROOT}/usr/bin/sihiza-hud" <<'EOF'
#!/usr/bin/env bash
export PYTHONPATH="/usr/lib/sihiza-hud/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m sihiza_hud "$@"
EOF
chmod 0755 "${BUILD_ROOT}/usr/bin/sihiza-hud"

cat > "${BUILD_ROOT}/usr/share/applications/sihiza-hud.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Sihiza HUD
Comment=Minimalist Linux Desktop, Network & Cloud Infrastructure HUD
Exec=/usr/bin/sihiza-hud
Icon=sihiza-hud
Terminal=false
Categories=System;Monitor;Utility;
StartupNotify=false
EOF

cat > "${BUILD_ROOT}/usr/lib/systemd/user/sihiza-hud.service" <<'EOF'
[Unit]
Description=Sihiza HUD Desktop & Cloud Monitor
After=graphical-session.target

[Service]
Type=simple
ExecStart=/usr/bin/sihiza-hud
Restart=on-failure
RestartSec=3

[Install]
WantedBy=graphical-session.target
EOF

cat > "${BUILD_ROOT}/DEBIAN/control" <<EOF
Package: ${PKG_NAME}
Version: ${VERSION}
Section: utils
Priority: optional
Architecture: all
Maintainer: Sihiza Tech <sihizatech@gmail.com>
Depends: python3 (>= 3.10), python3-gi, gir1.2-gtk-3.0, gir1.2-ayatanaappindicator3-0.1, libnotify-bin
Recommends: gir1.2-gtklayershell-0.1
Homepage: https://github.com/sihizatech-oss/sihiza-hud
Description: Minimalist Linux Desktop, Network & Cloud Infrastructure HUD
 Lightweight GTK 3 + Wayland LayerShell system monitor with root-cause
 connectivity diagnostics, Zabbix-compatible templates, and multi-severity alerts.
EOF

OUT_DEB="${ROOT_DIR}/dist/${PKG_NAME}_${VERSION}_all.deb"
dpkg-deb --build --root-owner-group "${BUILD_ROOT}" "${OUT_DEB}"
rm -rf "${BUILD_ROOT}"
echo "Built: ${OUT_DEB}"
