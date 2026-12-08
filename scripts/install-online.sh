#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${SIHIZA_HUD_REPO:-https://github.com/sihizatech-oss/sihiza-hud.git}"
INSTALL_HOME="${HOME}/.local/share/sihiza-hud"

echo "==> Sihiza HUD — One-Line Linux Installer"

if command -v apt-get >/dev/null 2>&1; then
  MISSING=()
  for pkg in python3-gi gir1.2-gtk-3.0 gir1.2-ayatanaappindicator3-0.1 libnotify-bin; do
    dpkg -s "${pkg}" >/dev/null 2>&1 || MISSING+=("${pkg}")
  done
  if [ ${#MISSING[@]} -gt 0 ]; then
    echo "Installing missing system packages: ${MISSING[*]}"
    sudo apt-get update -qq
    sudo apt-get install -y "${MISSING[@]}" gir1.2-gtklayershell-0.1 || sudo apt-get install -y "${MISSING[@]}"
  fi
fi

mkdir -p "$(dirname "${INSTALL_HOME}")"
if [ -d "${INSTALL_HOME}/.git" ]; then
  echo "Updating existing installation in ${INSTALL_HOME}..."
  git -C "${INSTALL_HOME}" pull --ff-only
else
  rm -rf "${INSTALL_HOME}"
  git clone --depth 1 "${REPO_URL}" "${INSTALL_HOME}"
fi

cd "${INSTALL_HOME}"
bash ./install.sh
echo "Done! Start with: systemctl --user restart sihiza-hud.service"
