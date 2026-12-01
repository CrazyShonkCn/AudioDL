# MediaDL

A local web UI for MP4/MKV video and WAV/MP3 audio, with quality selection, serial batches, cancellation, unfinished-task retries and Chinese/English controls.

**The latest version is 3.0.1.** Versions before 3.0 support audio only. MediaDL uses yt-dlp. Sites other than Bilibili and YouTube (Medal, for example) may work, depending on the URL, account permissions, site changes and engine version. Universal compatibility and DRM are not supported; see [Third-party site support](#third-party-site-support).

[中文](README.md)

## Quick start

1. Unpack MediaDL-v3.0.1-win64.zip and launch MediaDL.exe on Windows 10/11 x64. No Python installation is needed.
2. The browser opens a loopback address, normally http://127.0.0.1:8791/ . Occupied ports trigger fallback; relaunching opens the existing instance.
3. Existing engines are detected on first launch. Missing yt-dlp/FFmpeg files are downloaded from official sources, checked against SHA256 and tested. Setup and downloading online media require internet access.
4. Paste one HTTP(S) URL per line in the video or audio column, up to 200 URLs, deduplicated. Both columns share a destination. Each batch uses a fixed snapshot of its starting settings.
5. 中文 / EN changes language without resetting inputs or options. Engine logs and some diagnostic messages retain their original language.

## 3.0.1 fixed bugs

- **Downloads killed in the background**: the watchdog treated closing or unfocusing the page as an exit signal, so switching windows or closing the lid terminated a running job. The service now keeps running while a job is active and only exits through "Shut down".
- **Quality/format reverted by polling**: status polling overwrote the freshly selected options with stale server settings. UI choices are no longer reset by polling, and a lost connection shows an explicit recovery hint.
- **Silent subprocesses hung forever**: without log output there was no deadline, so a job sat in "running" until a restart. Subprocesses now have deadlines, plus connection/speed limits, bounded retries and process-tree cancellation.
- **Zero-byte output counted as success**: an empty file from the engine was reported as done. Outputs are verified before atomic replacement, and bad artifacts fail the job.
- **HTTPS certificate validation disabled**: the urllib fallback skipped certificate checks unconditionally, allowing interception. Validation is no longer disabled.
- **Concurrent requests overwrote each other**: several simultaneous `/api/start` calls could launch two jobs sharing one cache. Admission locks, a cross-process instance mutex, per-job cache directories and fixed parameters prevent this.
- **Cache written to the C: drive**: choosing D: as destination still staged intermediates in the system temp folder on C:. Caches now live in `.mediadl-cache` on the destination volume.
- **Local API without origin checks**: any web page could call the local API and post oversized bodies. Origins are checked and request sizes limited.
- Also: folder-picker buttons re-enabled by polling, missing recovery hints, and damaged engines being reused.

## 3.0.1 new features

- Cancel a job, retry unfinished items, view output paths, open the download folder.
- Repair engine, update yt-dlp, clear the Bilibili login cache (only Cache/Code Cache/GPU caches; Cookies are kept).
- `last_job.json` saves unfinished URLs and results; recovery is manual and never restarts automatically.
- Prefer an existing yt-dlp/Node from PATH; download and SHA256-verify only what is missing.

## Third-party site support

Sites other than Bilibili and YouTube are **not adapted in any way**; they are handed straight to yt-dlp, which ships extractors for well over a thousand sites. "Can it download" therefore mostly means "can this yt-dlp version download it".

Only two sites get special handling: Bilibili (CDN node rotation with retries and a separate login window) and YouTube (reuse the system Node to solve JavaScript challenges, prefer H.264/AAC).

**Likely to work**

- Public pages with no login and no DRM.
- Sites with an existing yt-dlp extractor that have not changed their layout recently.
- Direct links or pages exposing an mp4/webm stream.

Medal belongs here: a real `medal.tv` clip downloaded successfully (640×360 H.264 + AAC, 25 s, decoded without errors).

**Likely to fail**

- Private or paid content needing login, cookies or a membership (only Bilibili gets a login window).
- DRM-protected streaming (Netflix, Disney+, Prime Video and similar); yt-dlp does not support it.
- Sites whose layout changed before the extractor caught up — usually "unsupported URL" or a parse timeout.
- Region locks, age gates, CAPTCHAs.
- Live streams, danmaku, or comments that require a login.

**Even when it works, these are not guaranteed**

- Complete quality/audio: if the source only offers WebM, selecting MP4 reports "output did not match the selected container" instead of passing off another format; a silent source yields silent output.
- Metadata: with ffmpeg but no ffprobe, some sites log a metadata-probe warning that does not affect the result.
- Filenames, thumbnails and subtitles vary by site; only the audio/video payload is guaranteed.
- Stability: a site redesign can break it at any time — that is expected, not a bug in this program.

**When it fails**

The UI shows yt-dlp's error verbatim (usually the line starting with `ERROR:`). Try "Update engine" to get the newest yt-dlp and retry; if it still fails, the site is simply unsupported and no special workaround is added. This program does no login bypass, no DRM cracking, and offers no proxy or region-unlock features.

## Formats

Quality choices are resolution ceilings, not upscaling requests. MP4 prefers H.264/AAC and remuxes when needed. WebM is no longer accepted as MP4 success. Incompatible codecs cause failure with a suggestion to try MKV; no implicit lossy encoding occurs. MP4 does not guarantee every player's codec support. Original audio is retained if supplied by the source.

## Engines and login

Repair engines restores missing/damaged files. Update yt-dlp installs the verified official executable in MediaDL's own directory without modifying reused system copies. Updates are blocked during downloads. FFmpeg is not automatically upgraded. Network/certificate/checksum failures are reported, not bypassed.

Automatic setup includes ffmpeg.exe without a separate ffprobe. Some post-processing may warn about metadata probing. MP3, MP4 and one Medal sample passed testing; this does not establish that all post-processing works without ffprobe.

Bilibili login uses an isolated Edge/Chrome profile. Complete login yourself, then save in the main page. Saved cookies can expire. Clear login cache removes only selected Cache, Code Cache, GPU/shader directories when no login/download is active; Cookies, Local Storage and IndexedDB remain. Caches can regrow.

## Files and upgrading

Settings, engines, login files, logs and last_job.json remain under `%LOCALAPPDATA%/AudioDL/` for upgrade compatibility. Download caches are in the destination's .mediadl-cache; finished files go to the chosen folder, Downloads by default.

Shut down the old instance, back up its exe and replace it. Clear download caches only when no work or recovery is needed. The service listens on loopback, not the public network. Downloads contact source sites and engine providers; there is no media-upload feature. The exe is unsigned.

## License

This program is released under the **MediaDL Non-Commercial License (MNCL) v1.0**; the full text is in [LICENSE](LICENSE).

- Allowed: free use (personal, study, research, teaching, internal non-commercial), copying, modification, free sharing and redistribution, including modified versions.
- Conditions: keep the license and copyright notice; modified versions must be clearly marked as modified; distribution must not charge for the software itself.
- Prohibited: any commercial use; sale, rental, subscription or paid download; bundling into a commercial product or paid service; profiting directly or indirectly through advertising, sponsorship, donation sharing or traffic monetisation.
- Third-party components (yt-dlp, FFmpeg, etc.) keep their own licenses; this license does not change their terms.

## Build

Python 3.12 x64; the shared local/CI script pins PyInstaller 6.22.3.

```powershell
python -m unittest discover -s tests -v
./build.ps1
```

Output: dist/MediaDL.exe. Build resources remain in the source archive; the distribution avoids duplicate embedded icon/version inputs. Online audio/video, cross-volume and bilingual validation is recorded in the GitHub Release notes for 3.0.1.
