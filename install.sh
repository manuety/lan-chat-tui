#!/usr/bin/env bash
set -euo pipefail

REPO_URL="${CHAT_REPO_URL:-https://github.com/manuety/lan-chat-tui.git}"
INSTALL_DIR="${HOME}/.local/share/lan-chat-tui"

echo "[chat] Installing lan-chat-tui into ~/.local/bin ..."

if ! command -v python3 >/dev/null 2>&1; then
  echo "[chat] Error: python3 is required (3.11+)." >&2
  exit 1
fi

if command -v git >/dev/null 2>&1; then
  if [ -d "${INSTALL_DIR}/.git" ]; then
    git -C "${INSTALL_DIR}" fetch --depth 1 origin main
    git -C "${INSTALL_DIR}" reset --hard origin/main
  else
    mkdir -p "$(dirname "${INSTALL_DIR}")"
    git clone --depth 1 "${REPO_URL}" "${INSTALL_DIR}"
  fi
  python3 -m pip install --user --break-system-packages --no-deps --upgrade -e "${INSTALL_DIR}"
else
  python3 -m pip install --user --break-system-packages --no-deps --upgrade --force-reinstall "git+${REPO_URL}"
fi

echo
echo "[chat] Installed! Make sure ~/.local/bin is before /usr/bin in your PATH:"
echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
echo "[chat] Run 'chat' in your terminal to start (missing deps will be checked on first launch)."
