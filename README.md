# netbook-onair-sign

Turn an old netbook into a door-mounted **ON AIR** sign. When any of up to three streamers starts streaming in OBS, the screen lights up with a pulsing red border, an "On Air" banner, "Do Not Disturb" at the bottom and (optionally) the live Twitch video in the middle. When nobody is live and no status is set, the screen turns itself off.

Built and tested on an Acer Aspire One (Atom, ~1 GB RAM) running Debian 12 i686, so it is happy on very weak hardware.

## How it works

- **Trigger:** the sign page connects to each streamer's **OBS WebSocket (v5)** and listens for stream start/stop. Nothing is added to OBS and the streamers' PCs do no extra encoding.
- **Video:** the public Twitch player (capped quality, or "no video" for banner only). The most recently live streamer is shown.
- **Manual status:** from your phone, set "Do Not Disturb / Unavailable", "On a call", "Busy, knock first" or custom text, optionally on a timer.
- **Phone control page** (`http://doorsign.local/`): streamers, OBS addresses and passwords, Twitch channels, video quality, mute, screen-sleep toggle.
- **Network page** (`http://doorsign.local/network`): scan and join Wi-Fi, and change the Ethernet IP settings (DHCP or fixed). Ethernet changes use a router-style "Keep these settings?" countdown and roll back by themselves if you don't confirm, so a typo can't lock you out.
- **Hands-off:** auto-login, Firefox kiosk that restarts itself and never shows restore/crash prompts after a power cut, screen sleep via a small watcher.

## Install

1. Install a minimal Debian 12 (SSH server + standard system utilities, no desktop). Create a user (the examples use `door`).
2. Copy this folder to the netbook and, as root: `bash setup-netbook.sh door`
3. Optional: set the hostname (`hostnamectl set-hostname doorsign`) so `doorsign.local` works through avahi.
4. Reboot. Open `http://doorsign.local/` on your phone and add your streamers.

In each streamer's OBS: **Tools > WebSocket Server Settings**, enable it, and set a password. Enter `IP:4455` and the password on the control page.

### Hardware notes

- Written for an Intel GMA 945 (Xorg runs without acceleration) and a Broadcom BCM4311 Wi-Fi card (the b43 firmware installer is pulled from Debian's `contrib`). On other hardware you may want to remove those bits from `setup-netbook.sh`.
- Screen rotation: set `ROTATE` in `~/.xinitrc` (`normal`, `left`, `right`, `inverted`).
- The wired interface name is detected at install time and written into `/usr/local/sbin/doorsign-net`.

## Security

The control and network pages have **no login** and use plain HTTP, so Wi-Fi and OBS passwords cross the network unencrypted. Only run this on a network you trust (a home LAN behind a firewall). Do not expose it to the internet. The network page is applied through a small root helper (`doorsign-net`, called via a single sudo rule); it never runs shell commands.

## Files

| File | What it does |
|---|---|
| `onair.html` | The sign display page (runs in Firefox kiosk) |
| `control.html` | Phone control page |
| `network.html` | Wi-Fi and Ethernet settings page |
| `server.py` | Tiny Python web server: pages, status, settings, network API |
| `doorsign-net` | Root helper for Wi-Fi/Ethernet (with auto-rollback) |
| `display-watch.py` | Turns the screen off when there is nothing to show |
| `kiosk-user.js`, `firefox-policies.json` | Lightweight Firefox kiosk settings |
| `setup-netbook.sh` | One-shot installer for Debian |

## License

Free for **noncommercial** use under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): personal, hobby, educational, charity and similar uses are all fine. You can use, copy, change and share it, as long as you keep the license and the `NOTICE` file.

**Commercial use requires a separate paid license** (royalties). If you want to use this in a product or business, open an issue on this repository or contact the author through GitHub.
