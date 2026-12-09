A raspberry pi based touchscreen home display device I've made using claude.  It gets calendar events from Google Calendar, weather data from Open-Meteo, and it can stream music from local files, Spotify, and Soundcloud.

<img width="394" height="232" alt="raspidisplay1" src="https://github.com/user-attachments/assets/49e623ab-8493-4677-b19b-8c21f6620355" />
<img width="368" height="217" alt="raspidisplay2" src="https://github.com/user-attachments/assets/04967cd7-2736-46cb-8be2-8435d83db72f" />
<img width="378" height="231" alt="raspidisplay3" src="https://github.com/user-attachments/assets/7dd42970-c057-45f4-b901-f22a2d4a00cd" />



# Pi Home Display

An always-on dashboard for a Raspberry Pi 7" touchscreen (800×480), also runnable on Windows for development.

- **Weather** (Open-Meteo, free, no API key): current temperature (refreshed every 10 min), hourly forecast for the rest of today, 7-day forecast
- **Google Calendar**: today's agenda, "coming up this week", and a 7-day week view.
  Timed **appointments** and **all-day events** are shown in different colors.
- **Music player**: tap **Play music** to browse the Music folder and play `.mp3`, `.flac`, `.wav`, `.m4a`, `.aac`, `.ogg`, `.opus` and `.aiff` files (shows embedded cover art; shuffle/repeat; music keeps playing when you switch screens).
  `.aiff` is converted to WAV on the fly; `.wma` and other formats the browser can't play are converted with `ffmpeg` if it's installed.
  The music screen has three tabs: **Files**, **SoundCloud** (your likes and playlists) and **Spotify** (your playlists and liked songs, needs Premium) - see [Connecting SoundCloud and Spotify](#connecting-soundcloud-and-spotify).
- Touch: tap **Today / Week** (or swipe), tap a day in Week view for details. It returns to Today after 2 minutes idle.

How it works: a small Python server (`run.py`) fetches and caches the weather and calendar data, and a web page in `static/` displays it. On the Pi, Chromium shows that page full-screen.

```
run.py               start the server
app/                 weather.py, calendar_feed.py, server.py, config.py, music.py,
                     soundcloud.py, spotify.py, browser.py + signin_tab.py (sign-in pages in the dashboard's Chromium)
app/settings.py      the settings both settings pages are built from; setup_page.py serves the web one
static/              index.html, style.css, app.js, icons.js  (the UI), vkeyboard.js (on-screen keyboard),
                     settings-popup.js (gear popup), settings.html + settings.js (settings page for other computers),
                     vendor/hls.light.min.js (hls.js 1.5.20, Apache-2.0, for SoundCloud streams)
config.example.json  copied to config.json on first run (your settings; not committed)
pi/install.sh        one-time Pi setup (service + kiosk autostart)
dev.ps1              Windows dev launcher
```

## 1. Develop on Windows

```powershell
powershell -ExecutionPolicy Bypass -File .\dev.ps1
```

This creates `.venv`, installs dependencies, starts the server with auto-reload, and opens
`http://127.0.0.1:8080/?frame=800x480`, which shows the display at the Pi's exact size.
Edit the files in `static/` and refresh the browser. Changes to Python files restart the server automatically.

Useful URLs: `/?view=week`, `/?view=music`, `/api/weather`, `/api/calendar`.

## 2. Configure

Most settings can be changed while the display runs, and take effect straight away (no restart):

- **On the touchscreen:** the gear button on the home screen. Location, units, clock, colors, refresh times and the
  night-time screen schedule (text fields open an on-screen keyboard).
- **From a computer on your network:** the settings page, e.g. `http://192.168.1.50:8081/` (port `server.setup_port`;
  the gear popup shows the address). Everything above, plus Google calendars, Spotify and SoundCloud.

Both are built from one list of settings in `app/settings.py` (`FIELDS`): add a setting there and it appears on both
(give it `"scope": "web"` to keep it off the touchscreen). They save to `config.json`, which you can also edit by hand:

| Setting | Meaning |
|---|---|
| `location.name` | e.g. `"Denver, CO"` (looked up automatically), **or** set `latitude`/`longitude` |
| `units` | `"imperial"` (°F, mph) or `"metric"` |
| `clock_24h` | `true` for a 24-hour clock |
| `timezone` | leave `null` to use the computer's timezone, or e.g. `"America/Denver"` |
| `event_colors` | `appointment` (timed) and `all_day` colors |
| `display_schedule` | turns the screen off at `off` and back on at `on` (24-hour `"HH:MM"`, e.g. `"00:00"` and `"06:00"`). Touching the dark screen wakes it for `wake_minutes` (default 5) after the last touch. Set `enabled` to `false` to keep it on all the time |
| `music_folder` | leave `null` to use the system Music folder (`~/Music` on the Pi), or set a path |
| `calendars` | list of `{ "name", "ics_url", "color" }`. Set `color` to give a calendar its own color instead of the appointment/all-day colors |
| `spotify` | `client_id` and `client_secret` of your Spotify app (see below) |
| `chromium_path` | leave `null` to find Chromium/Chrome automatically |

Restart the server after editing `config.json` by hand (`Ctrl+C` and run again on Windows; `sudo systemctl restart home-display` on the Pi).

### Connecting Google Calendar

Until a calendar is configured, the display shows **sample data**.

1. Open [Google Calendar](https://calendar.google.com) on a computer → ⚙ **Settings**.
2. On the left, under *Settings for my calendars*, click your calendar → **Integrate calendar**.
3. Copy **Secret address in iCal format** (ends in `basic.ics`).
4. Paste it on the settings page under **Google calendars** (or as `ics_url` in `config.json`). Add one entry per calendar (family, work, etc.).

Treat that address like a password: anyone who has it can read the calendar. `config.json` is in `.gitignore` for this reason.
Google can take a few minutes to update this feed after you change an event.

### Connecting SoundCloud and Spotify

**SoundCloud** - set up from a computer (SoundCloud's own sign-in fails its captcha on the display). The SoundCloud
tab shows the address of the settings page, e.g. `http://192.168.1.50:8081/` (port `server.setup_port` in
`config.json`; only that page is served there, the rest of the dashboard stays reachable from the Pi only). Under **SoundCloud**:

- **Client ID** - SoundCloud's web client ID. On soundcloud.com open the developer tools -> **Network**, filter for
  `client_id`, and copy the value after `client_id=` from any `api-v2.soundcloud.com` request.
- **Profile address** - e.g. `soundcloud.com/your-name`: whose likes and playlists to show (public ones).
- **OAuth token** (optional) - the `oauth_token` cookie of a signed-in soundcloud.com, for private playlists/likes too.

They're checked with SoundCloud and saved in `config.json` under `"soundcloud"` (you can also edit them there). When
SoundCloud changes its client ID, a hidden tab of the dashboard's Chromium loads soundcloud.com and the new one is
saved automatically. **Sign out** on the SoundCloud tab clears them.

**Spotify sign-in** happens on the touchscreen: tapping **Sign in** opens Spotify's own sign-in page as a tab of the
dashboard's Chromium, in front of the dashboard; it closes by itself once you're signed in (or tap **Cancel**, top
right). The round **keyboard button** (bottom right) opens an on-screen keyboard with letters, numbers and symbols
(**?123 #+=**), Tab, arrows and Enter. No other browser is started: `pi/kiosk.sh` starts the dashboard's Chromium
with remote debugging on (127.0.0.1 only), which the server uses to open that tab (`app/signin_tab.py`).

**Spotify** - needs **Spotify Premium** and a free Spotify developer app (one-time):

1. Go to [developer.spotify.com/dashboard](https://developer.spotify.com/dashboard) -> **Create app**. Tick **Web API** and **Web Playback SDK**.
2. Add the Redirect URI shown on the display's Spotify tab: `http://127.0.0.1:8080/api/spotify/callback` (use your port if you changed it).
3. Enter the app's **Client ID** and **Client secret** on the settings page under **Spotify** (or in `config.json`
   under `"spotify"` and restart).
4. Open the Spotify tab and tap **Sign in to Spotify**.

Spotify plays in the dashboard page itself: it runs Spotify's Web Playback SDK, which makes the display a Spotify
Connect device called **Home Display** (it also shows up in the Spotify app on your phone). It needs Widevine
(`libwidevinecdm0`, installed by `pi/install.sh`); the server points the dashboard's Chromium at it on start-up.

## 3. Install on the Raspberry Pi

You need Raspberry Pi OS **with desktop** (Bookworm or newer) set to log in to the desktop automatically (the default).

1. Copy the project to the Pi, e.g. from Windows:
   ```powershell
   ssh pi@raspberrypi.local "mkdir -p ~/pi-home-display"
   scp -r app static pi run.py requirements.txt config.example.json config.json pi@raspberrypi.local:~/pi-home-display/
   ```
   (or put it in a git repo and `git clone` it on the Pi, then copy `config.json` over separately).
2. On the Pi:
   ```bash
   cd ~/pi-home-display
   bash pi/install.sh
   sudo reboot
   ```

After a reboot, the server starts as the `home-display` systemd service and Chromium opens full-screen on the display.

- Server logs: `journalctl -u home-display -f`
- Restart after config changes: `sudo systemctl restart home-display`
- Leave kiosk mode: plug in a keyboard and press `Alt+F4` (it reopens after 3 s; run `pkill -f kiosk.sh` first to stop that).
- Update the code: copy the files again and run `sudo systemctl restart home-display`. The page reloads every night at 3:30, or you can reboot.

**If the kiosk doesn't open on login:** some older desktop setups (Wayfire) ignore `~/.config/autostart`. In that case, add this to `~/.config/wayfire.ini`:
```ini
[autostart]
kiosk = /home/pi/pi-home-display/pi/kiosk.sh
```

**Touch Display 2 (720×1280, portrait):** the layout is built for the original 7" landscape screen. Rotate the display to landscape under *Screen Configuration*.
