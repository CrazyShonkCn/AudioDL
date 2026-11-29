# AudioDL

> A tiny audio downloader that runs on your own machine: paste a Bilibili / YouTube link, get a WAV or MP3.
> One single exe — no installer, no Python, no configuration.

**English** | [中文](README.md)

> The interface switches between Chinese and English with the `中文` / `EN` buttons at the
> top-left. In English the buttons are `Start extracting`, `Change folder`, `Shut down`, and the
> login button — `Log in to Bilibili` before you sign in, `Switch account` afterwards.

## Features

- **Web UI** — start it and a page opens at `http://127.0.0.1:8791`; paste links, click a button, done. No command line involved.
- **Batch downloads** — paste as many links as you like, they are handled one by one, and one failure does not stop the rest.
- **Automatic conversion** — WAV (lossless) by default, MP3 if you prefer.
- **Chinese / English UI** — switch with the `中文` / `EN` buttons at the top-left.
- **Bilibili login** — the built-in `Log in to Bilibili` button; scan a QR code or use your password, the session is saved and high-bitrate audio becomes available.
- **Zero dependencies** — on first run it downloads `yt-dlp` and `ffmpeg` (about 120 MB) by itself, then works fully offline.
- **Reuses what you already have** — if `ffmpeg` / `yt-dlp` are already on your machine (PATH, registry `App Paths`, `C:\ffmpeg\bin`, Scoop, Chocolatey, WinGet), they are used as-is and the download is skipped.
- **Local only** — no server, no upload, no telemetry. The only network traffic is the download itself.

## Quick start

1. Grab `AudioDL-v2.2.2-win64.zip` from Releases and unpack it anywhere — one extraction, everything is right there.

> Close the page (every tab) and the service exits within seconds — nothing is left
> running in the background. If the browser dies without notice, it exits after at
> most 90 seconds without any page connection.
2. Double-click `AudioDL.exe`. That's it.
3. Your browser opens the UI automatically (or visit `http://127.0.0.1:8791`).
4. Paste your links and press **Start extracting**.

The very first run spends a minute or two downloading `yt-dlp` and `ffmpeg` (~120 MB); there is a progress bar at the top of the page. After that it is instant.

> Already have `ffmpeg` / `yt-dlp` installed? The tool finds them and skips the download.
> Lookup order: the program's own `bin\` → registry `App Paths` → `PATH` → `C:\ffmpeg\bin`,
> `C:\Program Files\ffmpeg\bin`, Scoop `shims`, Chocolatey `bin`, WinGet `Links`.
> The "引擎 / Engine:" line in the UI tells you where each one came from.

## What's in the package

| File | Purpose |
| --- | --- |
| `AudioDL.exe` | The application. Double-click it; no Python or runtime needed. |
| `README.md` | This file (Chinese original). |
| `README_en.md` | English translation. |
| `version_info.txt` | Version metadata embedded into the exe (company, product, copyright). |
| `LICENSE` | MIT license. |
| `icons/deepseek.ico` | The icon source file used by the exe. |

## Bilibili login (optional but recommended)

You can download without logging in, but some videos only expose their high-bitrate audio track to logged-in users.

1. Click **登录 B站** — a separate browser window opens.
2. Log in with a QR code or your account/password.
3. Come back and click **保存登录信息**; you should see "已登录 B站（N 条）".

The session is stored locally at `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt` and is **never** uploaded anywhere.
To switch accounts, click **重新登录 B站**.

> The login uses its own browser profile (`%LOCALAPPDATA%\AudioDL\bili_profile`), completely isolated
> from the Edge / Chrome you use day to day. It never touches your history or your existing logins.

## File locations

| Thing | Where |
| --- | --- |
| Downloaded audio | `C:\Users\<you>\Downloads` by default; change it with **改保存路径** |
| Runtime data | `%LOCALAPPDATA%\AudioDL\` |
| `yt-dlp` / `ffmpeg` | `%LOCALAPPDATA%\AudioDL\bin\` |
| Bilibili session | `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt` |
| Log | `%LOCALAPPDATA%\AudioDL\server.log` |

## Requirements

- Windows 10 / 11, 64-bit
- Network access to Bilibili / YouTube (reaching YouTube is up to you; the tool does not provide any proxy)
- Nothing else — no Python, no ffmpeg, no install

## FAQ

**Windows says "Windows protected your PC"?**
The exe is not code-signed (a certificate costs hundreds to thousands per year), so SmartScreen warns you.
Click **More info → Run anyway**. The source is in this repository — read it, build it yourself if you like.

**567 / 403 / download failed?**
Bilibili has several CDN nodes and some of them reject certain regions or networks outright. The tool rotates
nodes and retries automatically. If an entire batch fails, the session has probably expired — log in again.

**"This video may be deleted or geo-restricted"?**
That is `yt-dlp` telling you the video is gone, author-only, or blocked in your region. Not a tool problem.

**Can I change the port?**
Edit `PORT = 8791` in the source and rebuild.

**What happens if I start it twice?**
Nothing bad. The second instance notices the port is taken, opens the already-running page in your browser and exits.

## HTTP API

The UI is a plain HTTP server, so you can script it:

| Method | Path | Description |
| --- | --- | --- |
| GET | `/api/ping` | Liveness and version |
| GET | `/api/state` | Current status, logs, output dir, cookie state |
| POST | `/api/start` | `{"urls": ["..."], "fmt": "wav"}` to start a job |
| POST | `/api/outdir` | `{"path": "D:\\music"}` to change the output folder |
| POST | `/api/login/start` | Open the Bilibili login window |
| POST | `/api/login/save` | Save the current session |
| POST | `/api/login/close` | Close the login window |
| POST | `/api/quit` | Shut the server down |
| POST | `/api/bye` | Sent by the page on unload; the process exits a few seconds later |

## Build it yourself

Python 3.10+ required:

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

Or manually:

```bash
pip install pyinstaller
pyinstaller --onefile --noconsole --name AudioDL ^
  --icon icons/deepseek.ico --version-file version_info.txt audio_dl.py
```

The result lands in `dist\AudioDL.exe`.

> Do **not** run the built exe from a OneDrive-synced folder: the one-file unpacker fails with
> `Could not create temporary directory`. Known limitation, nothing to fix.

## Tech

Pure Python standard library, no third-party runtime dependencies: `http.server` serves the UI,
`urllib` does the downloading, a hand-rolled minimal WebSocket client talks to CDP for cookies,
and `subprocess` drives `yt-dlp` and `ffmpeg`.

## Disclaimer

This tool is meant for personal study and for backing up content you have the right to access.
All downloaded audio and video remains the copyright of its original authors and platforms.
Do not redistribute or use it commercially. You are responsible for following the terms of service
of the platforms involved and your local laws.

## License

[MIT](LICENSE)
