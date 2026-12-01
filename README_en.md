# MediaDL

A local web UI for MP4/MKV video and WAV/MP3 audio, with quality selection, serial batches, cancellation, unfinished-task retries and Chinese/English controls.

**3.0.1 is prepared for release and has not been published.** Versions before 3.0 support audio only. MediaDL uses yt-dlp. Other sites such as Medal may work, depending on the URL, account permissions, site changes and engine version. Universal compatibility and DRM are not supported.

[中文](README.md)

## Quick start

Unpack MediaDL-v3.0.1-win64.zip and launch MediaDL.exe on Windows 10/11 x64. No Python installation is needed. The browser opens a loopback address, normally http://127.0.0.1:8791/ . Occupied ports trigger fallback; relaunching opens the existing instance.

Existing engines are detected. Missing yt-dlp/FFmpeg files are downloaded from official sources, checked against SHA256 and tested before installation. Setup and downloading online media require internet access.

Paste one HTTP(S) URL per line in the video or audio column, choose quality/format and download. Up to 200 URLs, deduplicated. Both columns share a destination. Each batch uses a fixed snapshot of its starting settings. 中文 / EN changes language without resetting choices. Engine logs and some diagnostic messages retain their original language.

## Reliability changes

- Closing/suspending the page no longer stops downloads. The service stays running by default. Shut down explicitly cancels active subprocesses and exits. Relaunching the exe returns to the running instance.
- Local choices are no longer overwritten by polling. Connection loss is shown explicitly.
- Atomic job admission, an instance mutex and per-URL caches prevent overlapping work.
- Cancel, retry unfinished work, result paths, open folder, repair/update engines and clear login caches.
- Silent subprocess deadlines, bounded network retries and process-tree cancellation reduce hangs.
- Temporary downloads use the selected volume's .mediadl-cache directory. Retry retains partial data where the engine/site supports resuming.
- last_job.json preserves pending URLs and results. Recovery is manual; retry uses current UI options.
- Damaged binaries are rejected. Downloads are verified before atomic replacement; certificate validation is never disabled.
- Node from PATH is enabled for YouTube JS challenges. Use a Node version supported by yt-dlp. Missing runtimes may restrict formats; relevant warnings remain visible.
- Folder controls stay disabled while a dialog is pending. API origins and request sizes are checked.

## Formats

Quality choices are resolution ceilings, not upscaling requests. MP4 prefers H.264/AAC and remuxes when needed. WebM is no longer accepted as MP4 success. Incompatible codecs cause failure with a suggestion to try MKV; no implicit lossy encoding occurs. MP4 does not guarantee every player's codec support. Original audio is retained if supplied by the source.

## Engines and login

Repair engines restores missing/damaged files. Update yt-dlp installs the verified official executable in MediaDL's own directory without modifying reused system copies. Updates are blocked during downloads. FFmpeg is not automatically upgraded. Network/certificate/checksum failures are reported, not bypassed.

Automatic setup includes ffmpeg.exe without a separate ffprobe. Some post-processing may warn about metadata probing. MP3, MP4 and one Medal sample passed testing; this does not establish that all post-processing works without ffprobe.

Bilibili login uses an isolated Edge/Chrome profile. Complete login yourself, then save in the main page. Saved cookies can expire. Clear login cache removes only selected Cache, Code Cache, GPU/shader directories when no login/download is active; Cookies, Local Storage and IndexedDB remain. Caches can regrow.

## Files and upgrading

Settings, engines, login files, logs and last_job.json remain under `%LOCALAPPDATA%/AudioDL/` for upgrade compatibility. Download caches are in the destination's .mediadl-cache; finished files go to the chosen folder, Downloads by default.

Shut down the old instance, back up its exe and replace it. Clear download caches only when no work or recovery is needed. The service listens on loopback, not the public network. Downloads contact source sites and engine providers; there is no media-upload feature. The exe is unsigned; third-party engines retain their own licenses.

## Build

Python 3.12 x64; the shared local/CI script pins PyInstaller 6.22.3.

```powershell
python -m unittest discover -s tests -v
./build.ps1
```

Output: dist/MediaDL.exe. Build resources remain in the source archive; the distribution avoids duplicate embedded icon/version inputs. See the accompanying report for online audio/video, cross-volume and bilingual download validation. Publishing a tag/Release is a separate authorized step.
