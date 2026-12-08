#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
VERSION="1.0.0"
ARCH="$(uname -m)"
APPDIR="${ROOT_DIR}/dist/SihizaHUD.AppDir"

rm -rf "${APPDIR}"
mkdir -p "${APPDIR}/usr/bin" "${APPDIR}/usr/lib/sihiza-hud" "${APPDIR}/usr/share/icons/hicolor/scalable/apps"

cp -r "${ROOT_DIR}/src" "${APPDIR}/usr/lib/sihiza-hud/"
find "${APPDIR}/usr/lib/sihiza-hud/src" -name "__pycache__" -type d -exec rm -rf {} +
cp -r "${ROOT_DIR}/assets" "${APPDIR}/usr/lib/sihiza-hud/"
cp -r "${ROOT_DIR}/examples" "${APPDIR}/usr/lib/sihiza-hud/"

cp "${ROOT_DIR}/assets/sihiza-hud.svg" "${APPDIR}/sihiza-hud.svg"
cp "${ROOT_DIR}/assets/sihiza-hud.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/sihiza-hud.svg"
cp "${ROOT_DIR}/assets/sihiza-hud-tray.svg" "${APPDIR}/usr/share/icons/hicolor/scalable/apps/sihiza-hud-tray.svg"

cat > "${APPDIR}/sihiza-hud.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Sihiza HUD
Comment=Minimalist Linux Desktop, Network & Cloud Infrastructure HUD
Exec=sihiza-hud
Icon=sihiza-hud
Terminal=false
Categories=System;Monitor;Utility;
StartupNotify=false
EOF

cat > "${APPDIR}/AppRun" <<'EOF'
#!/usr/bin/env bash
HERE="$(dirname "$(readlink -f "${0}")")"
export PYTHONPATH="${HERE}/usr/lib/sihiza-hud/src${PYTHONPATH:+:$PYTHONPATH}"
exec python3 -m sihiza_hud "$@"
EOF
chmod 0755 "${APPDIR}/AppRun"

if command -v appimagetool >/dev/null 2>&1; then
  OUT_IMG="${ROOT_DIR}/dist/SihizaHUD-${VERSION}-${ARCH}.AppImage"
  ARCH="${ARCH}" appimagetool "${APPDIR}" "${OUT_IMG}"
  echo "Built: ${OUT_IMG}"
else
  echo "AppDir prepared at: ${APPDIR}"
  echo "Install 'appimagetool' and run: appimagetool \"${APPDIR}\" \"${ROOT_DIR}/dist/SihizaHUD-${VERSION}-${ARCH}.AppImage\""
fi
