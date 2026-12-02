#!/usr/bin/env bash
# Opens the display full-screen in Chromium. Started automatically at desktop login.
# Press Alt+F4 (with a keyboard) to exit kiosk mode.
APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PORT="$(python3 -c "import json;print(json.load(open('$APP_DIR/config.json')).get('server',{}).get('port',8080))" 2>/dev/null || echo 8080)"
URL="http://127.0.0.1:$PORT/?kiosk=1"
PROFILE="$HOME/.config/home-display-chromium"

BROWSER="$(command -v chromium || command -v chromium-browser)"
if [ -z "$BROWSER" ]; then echo "Chromium not found" >&2; exit 1; fi

# Wait (up to ~2 min) for the server to come up.
for _ in $(seq 1 60); do
  curl -fs "http://127.0.0.1:$PORT/api/health" >/dev/null && break
  sleep 2
done

while true; do
  # Stop Chromium showing "restore pages?" after a power cut.
  PREFS="$PROFILE/Default/Preferences"
  if [ -f "$PREFS" ]; then
    sed -i 's/"exited_cleanly":false/"exited_cleanly":true/; s/"exit_type":"[^"]*"/"exit_type":"Normal"/' "$PREFS"
  fi

  # Keep Chromium's messages (GPU crashes etc.) for pi/diagnose.sh; start fresh when it gets big.
  LOG="$HOME/.cache/home-display-chromium.log"
  mkdir -p "$(dirname "$LOG")"
  [ -f "$LOG" ] && [ "$(stat -c %s "$LOG")" -gt 2000000 ] && mv -f "$LOG" "$LOG.old"
  echo "=== $(date) starting Chromium ===" >>"$LOG"

  # On boards with 1 GB of RAM or less (e.g. Pi 3) the GPU's shared memory (CMA) runs out and
  # Chromium draws garbled bands / freezes. Drawing in software avoids that entirely.
  # Set HOME_DISPLAY_GPU=1 to force GPU drawing, or 0 to force software drawing.
  GPU_FLAGS=""
  MEM_MB="$(awk '/MemTotal/ {print int($2/1024)}' /proc/meminfo)"
  if [ "${HOME_DISPLAY_GPU:-}" = "0" ] || { [ -z "${HOME_DISPLAY_GPU:-}" ] && [ "$MEM_MB" -le 1024 ]; }; then
    GPU_FLAGS="--disable-gpu"
  fi
  echo "memory ${MEM_MB} MB, gpu flags: ${GPU_FLAGS:-none}" >>"$LOG"

  # --remote-debugging-port=0: lets the dashboard's server (on this Pi only: it listens on 127.0.0.1) open the
  # SoundCloud / Spotify sign-in page as a tab of this browser and type into it (app/signin_tab.py).
  "$BROWSER" \
    --user-data-dir="$PROFILE" \
    --remote-debugging-port=0 \
    --kiosk "$URL" \
    --noerrdialogs \
    --disable-infobars \
    --disable-session-crashed-bubble \
    --disable-features=Translate \
    --overscroll-history-navigation=0 \
    --disable-pinch \
    --check-for-update-interval=31536000 \
    --password-store=basic \
    --autoplay-policy=no-user-gesture-required \
    $GPU_FLAGS \
    >>"$LOG" 2>&1

  sleep 3  # restart the browser if it ever exits/crashes
done
