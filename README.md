<div align="center">

# `chat` — Zero-Config LAN & Hotspot Terminal Chat

**Real-time terminal chat over your local network or mobile hotspot. Just type `chat`. No IPs, no ports, no client/server setup.**

[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg?style=flat-square&logo=python&logoColor=white)](https://www.python.org/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg?style=flat-square)](LICENSE)
[![Arch Linux](https://img.shields.io/badge/Arch%20Linux-pacman%20ready-1793D1?style=flat-square&logo=arch-linux&logoColor=white)](https://archlinux.org/)
[![Debian / Zorin OS](https://img.shields.io/badge/Debian%20%2F%20Zorin%20OS-apt%20ready-A81D33?style=flat-square&logo=debian&logoColor=white)](https://zorin.com/os/)

</div>

---

## Highlights

- **Zero-Config Discovery**: Type `chat` and it automatically discovers an active room on your LAN/hotspot via UDP broadcast/multicast (plus optional mDNS/Zeroconf). If a room exists, you join immediately; if not, your terminal becomes the host automatically.
- **Port 22/TCP (`sshd`) Friendly**: Never conflicts with an active `sshd` on port 22. Falls back cleanly to `2222+` (`Address already in use` handled gracefully) and supports SSH port-22 tunneling (`chat --ssh` or automatic fallback if `2222` is firewalled).
- **Auto Dependency Check**:
  - **Arch Linux**: Detects `/etc/arch-release` / `pacman` and offers to install missing packages (`python-textual`, `python-rich`, `python-pillow`) via `sudo pacman -S --needed ...` (with `pip` fallback only if needed).
  - **Zorin OS / Debian / Ubuntu**: Detects `apt` and prints the exact `apt` / `pip` install commands without blocking Arch.
  - Fast-path check (`importlib.util.find_spec`) takes `< 2 ms` when everything is installed.
- **Distinct User Colors**: Uses `$USER` by default (`--user <name>` or `/nick <name>` supported) and assigns collision-free colors (`<ColoredName> -> message`).
- **In-Memory Image Previews + On-Demand Save**:
  - Drag & drop an image path into the terminal (handles quotes, `\ `, and `file://` URIs) or use `/img <path>` to send in chunks.
  - **Never auto-saves on receive**: renders a 24-bit Unicode half-block (`▀`) preview directly in memory using `Pillow`, tagged with an ID (`img1`, `img2`, ...).
  - Click the **`Salva in Downloads`** button right below the preview (Kitty, Foot, Alacritty, GNOME Terminal, etc.) or run `/save img1` to export to `~/Downloads` (or `xdg-user-dir DOWNLOAD`).
- **Resilient**: Syncs the last **100 messages** to newcomers and handles `join`, `leave`, clean exit, and automatic host re-election / reconnect if the host disconnects.

---

## Quick Install (One-Liner)

### Option 1: Direct `pip` from GitHub (also updates existing install)
```bash
pip install --user --break-system-packages --no-deps --upgrade --force-reinstall git+https://github.com/manuety/lan-chat-tui.git
```

### Option 2: `curl` installer script
```bash
curl -sSL https://raw.githubusercontent.com/manuety/lan-chat-tui/main/install.sh | bash
```

> **Note on `/usr/bin/chat`**: Many Linux distros ship `/usr/bin/chat` (from `ppp`). Make sure `~/.local/bin` comes **before** `/usr/bin` in your `PATH`:
> ```bash
> export PATH="$HOME/.local/bin:$PATH"
> ```

---

## System Dependencies

On **Arch Linux** (Hyprland, Kitty / Foot / Alacritty), `chat` can install these automatically on first run, or you can pre-install them:
```bash
sudo pacman -S --needed python-textual python-rich python-pillow
# Optional mDNS support:
sudo pacman -S --needed python-zeroconf
```

On **Zorin OS / Debian / Ubuntu**:
```bash
sudo apt update && sudo apt install -y python3-rich python3-pil python3-textual
# If python3-textual is not in your distro's apt repo:
pip install --user --break-system-packages textual
```

---

## Usage & Commands

```bash
chat                # Auto-discover or host a LAN room using $USER
chat --user Alby    # Join with a custom nickname
chat --ssh          # Tunnel traffic over SSH port 22/TCP
chat --port 2222    # Prefer a specific TCP port when hosting
```

| Command | Action |
| --- | --- |
| `/users` | List connected users |
| `/nick <name>` | Change your nickname |
| `/port <num>` | Switch TCP port on the fly (e.g. `/port 2222`) |
| `/img <path>` | Send an image in chunks (or drag & drop the file) |
| `/save [id]` | Save `id` (e.g. `img1`) or latest image to `Downloads` |
| `/clear` | Clear chat scrollback |
| `/quit` | Leave and exit cleanly |
| `/help` | Show available commands |

---

## License

Released under the [MIT License](LICENSE).
