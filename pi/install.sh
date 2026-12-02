#!/usr/bin/env bash
# One-time setup on the Raspberry Pi (Raspberry Pi OS with desktop).
#   cd ~/pi-home-display && bash pi/install.sh
# - installs Python deps in .venv
# - runs the server as a systemd service (starts on boot, restarts on crash)
# - launches Chromium full-screen (kiosk) when the desktop logs in
# - turns off screen blanking
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
USER_NAME="$(id -un)"
cd "$APP_DIR"

echo "==> System packages"
sudo apt-get update
sudo apt-get install -y python3-venv python3-pip curl ffmpeg
# Widevine lets Chromium play Spotify (its player runs in the dashboard page).
sudo apt-get install -y libwidevinecdm0 || echo "Widevine not available: Spotify playback won't work"
if ! command -v chromium >/dev/null 2>&1 && ! command -v chromium-browser >/dev/null 2>&1; then
  sudo apt-get install -y chromium || sudo apt-get install -y chromium-browser
fi

echo "==> Python environment"
python3 -m venv .venv
.venv/bin/pip install --upgrade pip
.venv/bin/pip install -r requirements.txt
[ -f config.json ] || cp config.example.json config.json

# Lets the server read the touchscreen, so a touch can wake the screen when it's off for the night.
sudo usermod -aG input "$USER_NAME"

echo "==> Server service (home-display.service)"
sudo tee /etc/systemd/system/home-display.service >/dev/null <<EOF
[Unit]
Description=Home Display server
After=network-online.target
Wants=network-online.target

[Service]
User=$USER_NAME
WorkingDirectory=$APP_DIR
ExecStart=$APP_DIR/.venv/bin/python $APP_DIR/run.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
EOF
sudo systemctl daemon-reload
sudo systemctl enable home-display.service
sudo systemctl restart home-display.service

echo "==> Kiosk browser autostart"
chmod +x "$APP_DIR/pi/kiosk.sh"
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/home-display-kiosk.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Home Display Kiosk
Exec=$APP_DIR/pi/kiosk.sh
X-GNOME-Autostart-enabled=true
EOF

echo "==> Disable screen blanking"
if command -v raspi-config >/dev/null 2>&1; then
  sudo raspi-config nonint do_blanking 1 || true
fi

cat <<EOF

Done!
  - Edit $APP_DIR/config.json (location + calendar), then:  sudo systemctl restart home-display
  - Server logs:   journalctl -u home-display -f
  - Reboot to start the kiosk:  sudo reboot
EOF
