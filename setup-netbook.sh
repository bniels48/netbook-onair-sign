#!/bin/bash
# Netbook On Air sign: installer for a minimal Debian 12 (no desktop). Run as root from this folder:
#   bash setup-netbook.sh [USERNAME]        (default user: door)
# Afterwards: reboot, then open http://doorsign.local/ (or the netbook's IP) on your phone.
set -e
cd "$(dirname "$0")"
U="${1:-door}"
H="/home/$U"
id "$U" >/dev/null 2>&1 || { echo "User '$U' doesn't exist. Create it first, or: bash setup-netbook.sh yourname"; exit 1; }

# --- packages (contrib is only needed for the Broadcom Wi-Fi firmware installer) ---
CODENAME=$(. /etc/os-release && echo "$VERSION_CODENAME")
echo "deb http://deb.debian.org/debian/ $CODENAME contrib" > /etc/apt/sources.list.d/doorsign-contrib.list
apt-get update
apt-get install -y --no-install-recommends xorg openbox firefox-esr python3 unclutter avahi-daemon sudo wpasupplicant ifupdown iproute2
# Broadcom BCM43xx Wi-Fi (e.g. Acer Aspire One). Skip or fail harmlessly on other hardware.
apt-get install -y firmware-b43-installer || echo "(no b43 firmware installed; fine if your Wi-Fi works without it)"

# doorsign.local over IPv4 only: when a router changes its IPv6 addresses, avahi can mistake itself for another
# device and rename the sign to doorsign-2.local
sed -i "s/^#*use-ipv6=.*/use-ipv6=no/" /etc/avahi/avahi-daemon.conf && systemctl restart avahi-daemon || true

# --- app files ---
mkdir -p "$H/onair"
cp onair.html control.html config.html themes.html view.html server.py themes.py brightness.py weather.py nightshift.py tiktok.py display-watch.py "$H/onair/"
install -m 755 -o root -g root doorsign-net /usr/local/sbin/doorsign-net
# the wired interface name differs per machine (the helper defaults to enp2s0)
ETHIF=$(ls /sys/class/net | grep -E '^(en|eth)' | head -1)
[ -n "$ETHIF" ] && sed -i "s/^ETH = .*/ETH = \"$ETHIF\"/" /usr/local/sbin/doorsign-net
mkdir -p /var/lib/doorsign-net && chmod 700 /var/lib/doorsign-net
echo "$U ALL=(root) NOPASSWD: /usr/local/sbin/doorsign-net" > /etc/sudoers.d/doorsign-net
chmod 440 /etc/sudoers.d/doorsign-net
# the Aspire One AOA150's panel only listens to its embedded controller; this helper refuses to run on anything else
install -m 755 -o root -g root doorsign-backlight /usr/local/sbin/doorsign-backlight
echo "$U ALL=(root) NOPASSWD: /usr/local/sbin/doorsign-backlight" > /etc/sudoers.d/doorsign-backlight
chmod 440 /etc/sudoers.d/doorsign-backlight

# --- let the sign's user set the backlight (brightness slider on the settings page) ---
usermod -aG video "$U"
cat > /etc/udev/rules.d/90-doorsign-backlight.rules <<'EOT'
ACTION=="add", SUBSYSTEM=="backlight", RUN+="/bin/chgrp video /sys/class/backlight/%k/brightness", RUN+="/bin/chmod g+w /sys/class/backlight/%k/brightness"
EOT
udevadm control --reload && udevadm trigger -c add -s backlight || true

# --- auto-login on tty1 so it comes back by itself after a power cut ---
mkdir -p /etc/systemd/system/getty@tty1.service.d
cat > /etc/systemd/system/getty@tty1.service.d/autologin.conf <<EOT
[Service]
ExecStart=
ExecStart=-/sbin/agetty --autologin $U --noclear %I \$TERM
EOT

# --- web server on port 80 ---
cat > /etc/systemd/system/onair-web.service <<EOT
[Unit]
Description=On Air door sign web server
After=network.target

[Service]
User=$U
WorkingDirectory=$H/onair
ExecStart=/usr/bin/python3 $H/onair/server.py
Restart=always
RestartSec=2
AmbientCapabilities=CAP_NET_BIND_SERVICE

[Install]
WantedBy=multi-user.target
EOT
systemctl enable onair-web.service

# --- old Intel GMA 945: no glamor acceleration, use plain modesetting ---
mkdir -p /etc/X11/xorg.conf.d
cat > /etc/X11/xorg.conf.d/20-gma945.conf <<'EOT'
Section "Device"
    Identifier "Intel GMA 945"
    Driver "modesetting"
    Option "AccelMethod" "none"
EndSection
EOT

# --- Firefox: kiosk profile + policies ---
mkdir -p /etc/firefox/policies "$H/kiosk-profile"
cp firefox-policies.json /etc/firefox/policies/policies.json
cp kiosk-user.js "$H/kiosk-profile/user.js"

# --- start X on login; kiosk session ---
cat > "$H/.bash_profile" <<'EOT'
if [ -z "$DISPLAY" ] && [ "$(tty)" = "/dev/tty1" ]; then
  exec startx
fi
EOT
cat > "$H/.xinitrc" <<'EOT'
xset s off
xset -dpms
xset s noblank
unclutter -idle 1 &
openbox &
sleep 2
# Screen rotation: normal | left | right | inverted
ROTATE=normal
OUT=$(xrandr | awk '/^LVDS[^ ]* connected/{print $1; exit}')
if [ -n "$OUT" ] && [ "$ROTATE" != normal ]; then xrandr --output "$OUT" --rotate "$ROTATE"; fi
# turns the screen off while there is nothing to show
python3 /home/door/onair/display-watch.py &
export MOZ_CRASHREPORTER_DISABLE=1
P=$HOME/kiosk-profile
while true; do
  # after a power cut: clear stale lock files and any saved session so Firefox always starts clean
  rm -f "$P/lock" "$P/.parentlock"
  rm -rf "$P/sessionstore.jsonlz4" "$P/sessionstore-backups" "$P/crashes" "$P/minidumps"
  # wait for the web server (up to 90 s) so Firefox never lands on a connection-error page
  for i in $(seq 1 45); do (exec 3<>/dev/tcp/127.0.0.1/80) 2>/dev/null && break; sleep 2; done
  firefox-esr --kiosk --no-remote --profile "$P" http://localhost/onair.html
  sleep 2
done
EOT
sed -i "s#/home/door/onair#$H/onair#" "$H/.xinitrc"
chown -R "$U:$U" "$H/onair" "$H/kiosk-profile" "$H/.bash_profile" "$H/.xinitrc"

echo
echo "Done. Reboot, then open http://doorsign.local/ (or the netbook's IP) on your phone."
echo "Set the hostname first if you want that name:  hostnamectl set-hostname doorsign"
