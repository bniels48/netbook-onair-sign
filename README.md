# netbook-onair-sign

Turn an old netbook into a wall- or door-mounted **ON AIR** sign. When a streamer goes live in OBS or on TikTok, the screen lights up with a red frame that pulses to catch the eye: "On Air" across the top and "Do Not Disturb" along the bottom, with the weather still running inside. When nobody is live and no status is set, it shows a weather display during the hours you choose, and otherwise the screen turns itself off.

Built and tested on an Acer Aspire One (Atom, ~1 GB RAM) running Debian 12 i686, so it is happy on very weak hardware.

## How it works

- **Trigger:** the sign page connects to each streamer's **OBS WebSocket (v5)** and listens for stream start/stop. Nothing is added to OBS and the streamers' PCs do no extra encoding.
- **TikTok LIVE (optional):** add a TikTok username to a streamer and the sign checks once a minute whether that account is live (it asks TikTok's public web endpoint, the same lookup their website makes), then goes On Air. It is unofficial and can break if TikTok changes things; OBS detection is unaffected. A streamer can have OBS, TikTok or both.
- **Lost connections:** each OBS connection is checked every 20 seconds, so a PC that crashes mid-stream drops off the sign within about a minute.
- **Themes** (`http://doorsign.local/themes`): install looks from GitHub repositories and switch between them without a reload. The [starter pack](https://github.com/bniels48/doorsign-themes) has thirteen, and its README explains how to make your own.
- **Manual status:** from your phone, set "Do Not Disturb / Unavailable", "On a call", "Busy, knock first" or custom text, shown for 30 minutes, 1 or 2 hours, until a specific time of day (like 6 PM), or until you clear it.
- **Weather display:** current conditions, high and low, a seven-day forecast, a one-line summary of the day, and whether to bring a coat, snowsuit, snow boots or an umbrella. Fahrenheit or Celsius. Data comes from [Open-Meteo](https://open-meteo.com) (no account or key). After 8 PM the high, low and summary are for tomorrow, and say so.
- **Brightness:** a slider on the settings page sets the screen's real backlight as you drag it. On the Aspire One AOA150 that goes through the netbook's embedded controller, in ten steps, because its panel ignores the usual Linux control.
- **Night shift:** from sunset the screen's white point warms (a slider from 1000K, very red, to 6000K, barely warm; letting go of the slider previews it on the sign for 10 seconds), fully warm about 35 minutes later, and eases back to normal around sunrise. Sun position is computed locally from your ZIP's location (set in the Weather section). It scales each color channel through X RandR gamma ramps, so white itself gets warmer, which a plain gamma tweak can't do.
- **Weather wallpaper:** the background follows the conditions and time of day (clear sky with a sun glow, stars at night, dawn and dusk colors, drifting clouds, rain, snow, thunderstorms with lightning, fog). It is deliberately gentle, repainting every few seconds rather than smoothly, because the Atom netbook renders in software and smooth animation used almost all of its CPU. Can be switched off in settings.
- **Barometer:** sea-level pressure on a little dial whose needle follows the real reading, with a 3-hour trend arrow, and a note in the summary when it is changing fast.
- **Wind:** speed, an arrow and the direction it comes from. The arrow points where the wind is blowing as you see it standing in front of the sign (set the direction you face on the settings page).
- **Hourly forecast:** the next six hours (icon, temperature, chance of precipitation, dimmed under 20%) in a strip under the day summary; the gear chips sit inside the summary card. Can be switched off on the config page.
- **Sunrise and sunset:** a strip under the gear icons with sunrise, sunset, daylight length and a countdown to the next one (can be switched off in settings).
- **Moon and northern lights:** the moon phase is calculated locally. The aurora uses NOAA's Kp index (current estimate plus the next 24 hours), judged for your ZIP's geomagnetic latitude: green = should be visible (clouds aside), yellow = faint and low in the north, red = not visible. Both can be switched off in settings; the thresholds are constants at the top of the aurora section in `weather.py`.
- **Weather schedule:** by default the weather shows all the time (untick "Show the weather" to turn it off). Add one or more time windows (with days of the week) to limit it; outside them, with nothing live and no message, the screen sleeps.
- **Phone control page** (`http://doorsign.local/`): set or clear a status message and its timer.
- **View now** (`http://doorsign.local/view`): an exact live copy of the sign's screen on any phone, tablet or PC, for a quick look or as a desk display.
- **iPhone and iPad app:** [doorsign-ios](https://github.com/bniels48/doorsign-ios) puts these pages in an app with tabs, and keeps the screen on while you use it as a desk display.
- **Settings page** (`http://doorsign.local/config`): streamers, OBS addresses and passwords, TikTok names, weather (ZIP, units, schedule), screen sleep, plus Wi-Fi and Ethernet. Ethernet changes use a router-style "Keep these settings?" countdown and roll back by themselves if you don't confirm, so a typo can't lock you out.
- **Hands-off:** auto-login, Firefox kiosk that restarts itself and never shows restore/crash prompts after a power cut, screen sleep via a small watcher.

## Install

1. Install a minimal Debian 12 (SSH server + standard system utilities, no desktop). Create a user (the examples use `door`).
2. Copy this folder to the netbook and, as root: `bash setup-netbook.sh door`
3. Optional: set the hostname (`hostnamectl set-hostname doorsign`) so `doorsign.local` works through avahi.
4. Reboot. Open `http://doorsign.local/config` on your phone and add your streamers (and your weather ZIP code, if you want the weather).

In each streamer's OBS: **Tools > WebSocket Server Settings**, enable it, and set a password. Enter `IP:4455` and the password on the settings page.

### Hardware notes

- Written for an Intel GMA 945 (Xorg runs without acceleration) and a Broadcom BCM4311 Wi-Fi card (the b43 firmware installer is pulled from Debian's `contrib`). On other hardware you may want to remove those bits from `setup-netbook.sh`.
- Screen rotation: set `ROTATE` in `~/.xinitrc` (`normal`, `left`, `right`, `inverted`).
- The wired interface name is detected at install time and written into `/usr/local/sbin/doorsign-net`.

## Security

The control and settings pages have **no login** and use plain HTTP, so Wi-Fi and OBS passwords cross the network unencrypted when you type them in. Saved OBS passwords are never sent back to a browser, other websites can't press the sign's buttons through your browser, and only the pages themselves can be downloaded. Only run this on a network you trust (a home LAN behind a firewall). Do not expose it to the internet. The network page is applied through a small root helper (`doorsign-net`, called via a single sudo rule); it never runs shell commands.

## Files

| File | What it does |
|---|---|
| `onair.html` | The sign display page (runs in Firefox kiosk) |
| `control.html` | Phone control page (status messages and timer) |
| `config.html` | Settings page: streamers, weather, screen, Wi-Fi, Ethernet |
| `themes.html` | Theme chooser |
| `view.html` | Live copy of the sign for other screens |
| `server.py` | Tiny Python web server: pages, status, settings, network API |
| `themes.py` | Theme repositories: download, check, install, switch |
| `weather.py` | Weather fetching, gear advice, summary and schedule logic |
| `doorsign-net` | Root helper for Wi-Fi/Ethernet (with auto-rollback) |
| `display-watch.py` | Turns the screen off when there is nothing to show, and applies night shift |
| `nightshift.py` | Sun position, color temperature math, and the X RandR white-point setter |
| `brightness.py` | The screen's backlight |
| `doorsign-backlight` | Root helper: panel brightness on the Aspire One AOA150 |
| `tiktok.py` | Optional TikTok LIVE check (polls TikTok's public web endpoint once a minute per username) |
| `kiosk-user.js`, `firefox-policies.json` | Lightweight Firefox kiosk settings |
| `tests/test_sign.py` | Tests: `python3 tests/test_sign.py` |
| `setup-netbook.sh` | One-shot installer for Debian |

## License

Free for **noncommercial** use under the [PolyForm Noncommercial License 1.0.0](LICENSE.md): personal, hobby, educational, charity and similar uses are all fine. You can use, copy, change and share it, as long as you keep the license and the `NOTICE` file.

**Commercial use requires a separate paid license** (royalties). If you want to use this in a product or business, open an issue on this repository or contact the author through GitHub.
