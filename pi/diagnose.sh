#!/usr/bin/env bash
# Collects information for troubleshooting display problems.
#   bash pi/diagnose.sh          -> writes ~/home-display-diagnose.txt
# It asks you to reproduce the problem on the touchscreen part-way through.
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# Use the desktop user's home even when run with sudo.
USER_HOME="$(getent passwd "${SUDO_USER:-$(id -un)}" | cut -d: -f6)"
USER_HOME="${USER_HOME:-$HOME}"
OUT="$USER_HOME/home-display-diagnose.txt"
PORT="$(python3 -c "import json;print(json.load(open('$APP_DIR/config.json')).get('server',{}).get('port',8080))" 2>/dev/null || echo 8080)"
LOG="$USER_HOME/.cache/home-display-chromium.log"
HOME="$USER_HOME"

section() { echo; echo "===== $* ====="; }
snapshot() {
  section "memory ($1)"; free -m
  section "CMA / GPU memory ($1)"; grep -i -E "cma" /proc/meminfo; vcgencmd get_mem gpu 2>/dev/null
}

{
  section "system"
  date; uname -a; cat /proc/device-tree/model 2>/dev/null; echo
  grep -E "PRETTY_NAME" /etc/os-release
  echo "session: ${XDG_SESSION_TYPE:-?} ${DESKTOP_SESSION:-}"
  (command -v chromium || command -v chromium-browser) | xargs -r -I{} {} --version 2>/dev/null
  "$APP_DIR/.venv/bin/python" -c "import mutagen; print(\"mutagen\", mutagen.version_string)" 2>&1 | tail -1
  section "config.txt display/GPU lines"
  grep -h -E "^(dtoverlay|gpu_mem|max_framebuffers|hdmi|display)" /boot/firmware/config.txt /boot/config.txt 2>/dev/null
  snapshot "before"
  section "music API"
  curl -s -o /tmp/hd-music.json -w "status %{http_code}, %{time_total}s\n" "http://127.0.0.1:$PORT/api/music/browse"
  head -c 600 /tmp/hd-music.json; echo
  ls -la "$HOME/Music" 2>&1 | head -20
} >"$OUT" 2>&1

DMESG_BEFORE="$(sudo dmesg | wc -l)"
LOG_BEFORE="$( [ -f "$LOG" ] && wc -l <"$LOG" || echo 0)"
echo
echo "Now tap 'Play music' on the touchscreen and wait until the glitch happens"
echo "(or ~20 seconds if nothing happens). Then come back here and press Enter."
read -r _

{
  snapshot "after"
  section "kernel messages since start"
  sudo dmesg | tail -n +"$((DMESG_BEFORE + 1))" | tail -80
  section "Chromium messages since start"
  if [ -f "$LOG" ]; then tail -n +"$((LOG_BEFORE + 1))" "$LOG" | tail -120; else echo "(no Chromium log yet - reboot once after updating pi/kiosk.sh)"; fi
  section "server log"
  journalctl -u home-display -n 30 --no-pager
  section "music start-up timing (slow starts / conversions)"
  journalctl -u home-display --since "-1 day" --no-pager | grep -E "Music slow start|Convert" | tail -20
  section "Spotify (player in the dashboard; needs Widevine)"
  dpkg -s libwidevinecdm0 2>/dev/null | grep -E "^(Status|Version|Architecture)" || echo "libwidevinecdm0: not installed"
  echo "system arch: $(dpkg --print-architecture), chromium: $(dpkg -s chromium 2>/dev/null | grep ^Architecture || dpkg -s chromium-browser 2>/dev/null | grep ^Architecture)"
  ls -R /opt/WidevineCdm 2>&1 | head -12
  echo "model: $(tr -d '\000' </proc/device-tree/model 2>/dev/null), page size: $(getconf PAGESIZE), kernel: $(uname -r)"
  file -L /usr/lib/chromium/chromium /usr/lib/chromium-browser/chromium-browser 2>/dev/null | cut -c1-120
  for f in "$HOME"/.config/chromium*/WidevineCdm/latest-component-updated-widevine-cdm; do
    [ -f "$f" ] && echo "$f: $(cat "$f")"
  done
  grep -i -E "widevine|cdm" "$HOME/.cache/home-display-chromium.log" 2>/dev/null | tail -10
  echo "dashboard browser remote debugging (for sign-in): $(cat "$HOME/.config/home-display-chromium/DevToolsActivePort" 2>/dev/null | head -1 || echo 'off - reboot after updating pi/kiosk.sh')"
  journalctl -u home-display --since "-1 day" --no-pager | grep -i -E "spotify|soundcloud" | tail -20
  section "audio outputs"
  (wpctl status 2>/dev/null || pactl list short sinks 2>/dev/null || aplay -l 2>/dev/null) | head -40
} >>"$OUT" 2>&1

echo "Saved to $OUT"
