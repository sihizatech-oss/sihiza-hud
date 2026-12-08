#!/usr/bin/env bash
set -euo pipefail

PURGE="${1:-}"

if command -v systemctl >/dev/null 2>&1; then
  systemctl --user stop sihiza-hud.service >/dev/null 2>&1 || true
  systemctl --user disable sihiza-hud.service >/dev/null 2>&1 || true
  systemctl --user daemon-reload >/dev/null 2>&1 || true
fi

rm -f "${HOME}/.local/bin/sihiza-hud"
rm -f "${HOME}/.local/share/icons/hicolor/scalable/apps/sihiza-hud.svg"
rm -f "${HOME}/.local/share/applications/sihiza-hud.desktop"
rm -f "${HOME}/.config/systemd/user/sihiza-hud.service"

if [ "${PURGE}" = "--purge" ]; then
  rm -rf "${HOME}/.config/sihiza-hud"
  echo "Removed Sihiza HUD and purged ~/.config/sihiza-hud."
else
  echo "Removed Sihiza HUD (kept ~/.config/sihiza-hud; pass --purge to remove)."
fi
