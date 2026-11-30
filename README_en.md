# MediaDL

> A **local audio & video downloader**: paste a link, keep the video as MP4 (with its
> original audio), or extract just the sound as WAV / MP3. Single-file exe, no install,
> no Python, no configuration.

[中文](README.md) | **English**

> **Versions before 3.0 (2.0 / 2.1 / 2.2) only downloaded audio.** Video (MP4 / MKV) arrived in 3.0;
> upgrading from 2.x keeps your login and settings.

> **Not just Bilibili / YouTube.** The tool is built on yt-dlp, so most web video sites
> work too — Weibo, Twitter/X, TikTok, Twitch, Vimeo, Medal, videos embedded in forums
> and blogs, and anything else yt-dlp recognises. They are **not** specifically
> supported, though: on some sites you may only get audio, or only video, or nothing at
> all (login walls, DRM, unusual players). Treat those as a bonus. Only Bilibili and
> YouTube have been tested and tuned.

> The UI switches between 中文 / EN with the two buttons in the top-left. In the English
> UI the buttons are `Download video` / `Download audio`, `Change folder`, `Shut down`,
> and `Log in to Bilibili` / `Switch account`.

## Features

- **Web UI** — opens `http://127.0.0.1:8791` in your browser; no command line needed
- **Two columns: video and audio** — paste video links on the left for MP4 (audio included),
  audio links on the right for sound only; both share one output folder
- **Quality and container** — best / 1080p / 720p / 480p / 360p, MP4 or MKV
- **Batch downloads** — paste many links at once; one failure does not stop the rest
- **Format conversion** — WAV (uncompressed) or MP3
- **Bilingual UI** — one-click 中文 / EN switch
- **Bilibili login** — a built-in login window; credentials are kept locally and unlock
  higher-bitrate audio
- **Zero dependencies** — yt-dlp and ffmpeg are downloaded on first run, then it works offline
- **Reuses existing engines** — if ffmpeg / yt-dlp are already installed (PATH, registry
  App Paths, `C:\ffmpeg\bin`, Scoop, Chocolatey, WinGet) they are used as-is and the
  ~120 MB download is skipped
- **Fully local** — no server, no uploads, only the download itself touches the network

## About video downloads

- Videos keep their **original audio**: on Bilibili the streams are merged, on YouTube a
  H.264 + AAC pair is preferred so the resulting MP4 plays in Windows' own player and in
  most editors. (The default pick would be AV1 + Opus, which many players refuse to play —
  black screen, no sound.)
- Choose MKV for maximum quality: codecs that MP4 cannot hold (AV1, VP9, Opus) fit in MKV,
  but general player support is weaker.
- With "best" the actual resolution depends on the source and on your login state
  (Bilibili needs a login for HD).
- The progress bar shows a percentage and the current stage (download / merge / transcode).

## Quick start

1. Download `MediaDL-v3.0.0-win64.zip` from Releases and unzip it anywhere — one unzip,
   the files sit right there
2. Double-click `MediaDL.exe`; no installer, no Python
3. The browser opens automatically (otherwise visit `http://127.0.0.1:8791`)
4. Paste links on the left and press `Download video`, or on the right and press
   `Download audio`

> Closing the page (all tabs) shuts the server down a few seconds later. With no page
> connected at all it exits after 90 seconds.

The first run downloads yt-dlp and ffmpeg (~120 MB, progress bar at the top). Existing
installations are detected first: program `bin\` → registry App Paths → `PATH` →
`C:\ffmpeg\bin`, `C:\Program Files\ffmpeg\bin`, Scoop `shims`, Chocolatey `bin`,
WinGet `Links`. The "Engine:" line in the UI says where each component came from.

## Bilibili login (optional, recommended)

Logging in unlocks high-bitrate audio and HD video.

1. Press `Log in to Bilibili` — a separate browser window opens
2. Scan the QR code or sign in
3. Press `Save login` back in the main window until it says `logged in (N cookies)`

Cookies are stored in `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt` and never leave your
machine. Use `Switch account` to log in as someone else.

> The login window uses its own profile directory (`%LOCALAPPDATA%\AudioDL\bili_profile`),
> completely separate from your normal Edge / Chrome profile.

## Files

> The runtime folder keeps the old `AudioDL` name on purpose: upgrading from 2.x then keeps your
> login, settings and already-downloaded yt-dlp / ffmpeg in place.

| What | Where |
| --- | --- |
| Downloaded video / audio | `C:\Users\<you>\Downloads` by default, changeable with `Change folder` |
| Runtime data | `%LOCALAPPDATA%\AudioDL\` |
| yt-dlp / ffmpeg | `%LOCALAPPDATA%\AudioDL\bin\` |
| Bilibili cookies | `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt` |
| Log | `%LOCALAPPDATA%\AudioDL\MediaDL.log` |

## Requirements

- Windows 10 / 11, 64-bit
- Network access to the target site (YouTube access is your own problem)
- No Python, ffmpeg or anything else needed

## FAQ

**"Windows protected your PC"?**
The exe is not code-signed, so SmartScreen warns. Click "More info" → "Run anyway".
The source is in this repository; you can read it and build it yourself.

**The folder picker opened behind other windows?**
That was a 2.2.2 bug (a background process' dialog has no foreground rights). Fixed in
3.0.0 — the dialog now comes to the front.

**567 / 403 / download failed?**
Bilibili has several CDN nodes and some reject certain regions. The tool retries other
nodes automatically. If a whole batch fails, the login has probably expired — log in again.

**"This video may be deleted or geo-restricted"?**
That is yt-dlp reporting a removed, private or region-locked video, not a tool problem.
Some Bilibili videos block non-Chinese IPs outright.

**The downloaded video will not play?**
Check the container. MP4 is forced to H.264 + AAC (widest support); MKV may contain
AV1 / VP9 / Opus and needs a recent player.

**Change the port?**
Edit `PORT = 8791` in the source and rebuild.

**Two instances?**
The second one detects the running server, opens the browser at it and exits.

## HTTP API

Once the server runs, scripts can drive it:

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/ping` | Liveness and version |
| GET | `/api/state` | Status, progress, logs, output folder, quality settings, cookie state |
| POST | `/api/start` | Start a job (see below) |
| POST | `/api/outdir` | `{"outdir": "D:\\video"}` — shared output folder |
| POST | `/api/pick` | Open the native folder picker, returns the chosen path |
| POST | `/api/login/start` | Open the Bilibili login window |
| POST | `/api/login/save` | Save the current cookies |
| POST | `/api/login/close` | Close the login window |
| POST | `/api/quit` | Shut down |
| POST | `/api/bye` | Sent by the page on unload; exits a few seconds later |

`/api/start` bodies:

```json
{"urls": ["https://www.youtube.com/watch?v=..."], "mode": "video", "quality": "720", "container": "mp4"}
{"urls": ["https://www.bilibili.com/video/BV..."], "mode": "audio", "fmt": "mp3"}
```

- `mode`: `video` or `audio`
- `quality` (video only): `best` / `1080` / `720` / `480` / `360`
- `container` (video only): `mp4` / `mkv`
- `fmt` (audio only): `wav` / `mp3`

## Build it yourself

Python 3.10+:

```powershell
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

or manually:

```bash
pip install pyinstaller
pyinstaller --onefile --noconsole --name MediaDL ^
  --icon icons/deepseek.ico --version-file version_info.txt audio_dl.py
```

The result is `dist\MediaDL.exe` (~7.4 MB). Installing [UPX](https://upx.github.io/) before
building lets PyInstaller compress the embedded Python runtime, shrinking it further at the
cost of a few dozen milliseconds at startup (and the occasional antivirus false positive).

> Do not run the exe from a OneDrive-synced folder: the one-file unpack fails there
> (`Could not create temporary directory`).

## Stack

Pure Python standard library: `http.server` for the UI, `urllib` for downloads, a minimal
WebSocket client over CDP for cookies, `subprocess` to drive yt-dlp and ffmpeg.

## Disclaimer

For personal study and backing up content you are allowed to access. Downloaded media
belongs to its authors and platforms; do not redistribute or sell it. You are responsible
for complying with each site's terms of service and local law.

## License

[MIT](LICENSE)
