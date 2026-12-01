# -*- coding: utf-8 -*-
"""
MediaDL - local web audio/video downloader (MP4/MKV/WAV/MP3)

Portable build: single .exe. On first run it downloads yt-dlp.exe and
ffmpeg.exe into %LOCALAPPDATA%\\AudioDL\\bin (about 150 MB, once).
Everything else lives in the same folder (settings.json, cookies, log).

Dev run:   python audio_dl.py
Frozen run: MediaDL.exe   (opens http://127.0.0.1:8791/)
"""
import hashlib
import queue
import secrets
from urllib.parse import urlsplit
import base64
import errno
import json
import os
import re
import shutil
import socket
import ssl
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

APP_NAME = "MediaDL"
# 2.x 叫 AudioDL，数据目录沿用旧名，升级上来才不会丢登录态和设置
LEGACY_NAME = "AudioDL"
APP_VERSION = "3.0.1"
CREATE_NO_WINDOW = 0x08000000
UA_BROWSER = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
ENV = dict(os.environ, PYTHONIOENCODING="utf-8", PYTHONUTF8="1")
PORT = int(os.environ.get("AUDIODL_PORT", "8791"))

YTDLP_URL = "https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe"
FFMPEG_URL = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"

# ---------------------------------------------------------------- paths
def _app_dir():
    if getattr(sys, "frozen", False):
        return os.path.dirname(os.path.abspath(sys.executable))
    return os.path.dirname(os.path.abspath(__file__))


APP_DIR = _app_dir()
if getattr(sys, "frozen", False):
    DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or APP_DIR, LEGACY_NAME)
else:
    DATA_DIR = APP_DIR
BIN_DIR = os.path.join(DATA_DIR, "bin")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
LOG_PATH = os.path.join(DATA_DIR, "MediaDL.log")
COOKIE_CANDIDATES = [
    os.path.join(DATA_DIR, "bilibili_cookies.txt"),
    os.path.join(APP_DIR, "bilibili_cookies.txt"),
    os.path.join(APP_DIR, "bilibili_cookies.txt"),
]

LEGACY_BIN = os.path.join(os.path.expanduser("~"), "Downloads", "tools")

VIDEO_QUALITIES = {
    "best": "bv*+ba/b",
    "1080": "bv*[height<=1080]+ba/b[height<=1080]",
    "720": "bv*[height<=720]+ba/b[height<=720]",
    "480": "bv*[height<=480]+ba/b[height<=480]",
    "360": "bv*[height<=360]+ba/b[height<=360]",
}
AUDIO_FORMATS = ("wav", "mp3")
VIDEO_CONTAINERS = ("mp4", "mkv")

DEFAULT_SETTINGS = {
    "outdir": os.path.join(os.path.expanduser("~"), "Downloads"),
    "fmt": "wav",
    "quality": "best",
    "container": "mp4",
}

_slock = threading.Lock()


def load_settings():
    data = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            loaded = json.load(fh)
        if isinstance(loaded, dict):
            data.update({k: v for k, v in loaded.items() if k in data and isinstance(v, str)})
    except Exception:
        pass
    if not os.path.isdir(data.get("outdir") or ""):
        data["outdir"] = DEFAULT_SETTINGS["outdir"]
    return data


def save_settings(**changes):
    with _slock:
        updated = dict(SETTINGS, **changes)
        os.makedirs(DATA_DIR, exist_ok=True)
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", dir=DATA_DIR, encoding="utf-8",
                                             delete=False) as fh:
                temp_path = fh.name
                json.dump(updated, fh, ensure_ascii=False, indent=2)
            os.replace(temp_path, SETTINGS_PATH)
            temp_path = None
            SETTINGS.update(changes)
        finally:
            if temp_path is not None:
                os.unlink(temp_path)


SETTINGS = load_settings()

# ------------------------------------------------------------- auto shutdown
# 网页全部关掉后自动退出进程，避免每次关浏览器 exe 还在后台跑。
_SHUT_LOCK = threading.Lock()
_STARTED_AT = time.monotonic()
_LAST_SEEN = _STARTED_AT
_BYE_AT = 0.0
_EVER_SEEN = False
IDLE_SECONDS = float(os.environ.get("AUDIODL_IDLE_SECONDS", "0"))
BYE_GRACE = float(os.environ.get("AUDIODL_BYE_GRACE", "8"))
WARMUP_SECONDS = float(os.environ.get("AUDIODL_WARMUP_SECONDS", "180"))


def touch_page(bye=False):
    """记录页面活动时间；bye=True 表示页面正在关闭。"""
    global _LAST_SEEN, _BYE_AT, _EVER_SEEN
    now = time.monotonic()
    with _SHUT_LOCK:
        _LAST_SEEN = now
        _EVER_SEEN = True
        _BYE_AT = now if bye else 0.0


def _watchdog():
    print("[watchdog] started idle=%s grace=%s warmup=%s port=%s"
          % (IDLE_SECONDS, BYE_GRACE, WARMUP_SECONDS, PORT), flush=True)
    while True:
        time.sleep(1.5)
        now = time.monotonic()
        with _SHUT_LOCK:
            last, bye, seen = _LAST_SEEN, _BYE_AT, _EVER_SEEN
        try:
            if JOB.status == "running" or not PREP["done"] or LOGIN["open"]:
                continue
            if not seen:
                if now - _STARTED_AT > WARMUP_SECONDS:
                    print("[watchdog] no page ever opened, exiting", flush=True)
                    os._exit(0)
                continue
            # Page closure is not a reliable lifecycle signal (sleeping/discarded tabs).
            if IDLE_SECONDS > 0 and now - last >= IDLE_SECONDS:
                print("[watchdog] no page for %.0f s, exiting" % (now - last), flush=True)
                os._exit(0)
        except Exception:
            pass


# 和「已下载就跳过」有关的：常见安装位置 + 注册表查询
_COMMON_BIN_DIRS = (
    r"C:\ffmpeg\bin",
    r"C:\Program Files\ffmpeg\bin",
    r"C:\Program Files (x86)\ffmpeg\bin",
    os.path.join(os.environ.get("LOCALAPPDATA") or "", r"Programs\ffmpeg\bin"),
    os.path.join(os.environ.get("LOCALAPPDATA") or "", r"Microsoft\WinGet\Links"),
    os.path.join(os.environ.get("USERPROFILE") or "", r"scoop\shims"),
    r"C:\ProgramData\chocolatey\bin",
)

_BIN_CACHE = {}
BIN_SOURCE = {}


def _works(path, name):
    """跑一下 --version 确认这确实是能用的 ffmpeg / yt-dlp。"""
    if not path or not os.path.isfile(path):
        return False
    flag = "-version" if name == "ffmpeg" else "--version"
    try:
        out = subprocess.run([path, flag], capture_output=True, timeout=10,
                             creationflags=CREATE_NO_WINDOW)
        return out.returncode == 0 and bool((out.stdout or b"") + (out.stderr or b""))
    except Exception:
        return False


def _registry_binary(name):
    """有些安装包会写 App Paths，这是最准的「系统里已装」信号。"""
    try:
        import winreg
    except Exception:
        return None
    exe = name + ".exe"
    sub = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\\" + exe
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, sub) as key:
                value, _ = winreg.QueryValueEx(key, "")
        except Exception:
            continue
        if value:
            value = value.strip().strip('"')
            if _works(value, name):
                return value
    return None


def _system_binary(name):
    """返回 (path, 来源说明) —— 找系统里已经装好的。"""
    found = _registry_binary(name)
    if found:
        return found, "注册表"
    for candidate in (shutil.which(name), shutil.which(name + ".exe")):
        if candidate and _works(candidate, name):
            return candidate, "PATH"
    for folder in _COMMON_BIN_DIRS:
        if not folder:
            continue
        candidate = os.path.join(folder, name + ".exe")
        if _works(candidate, name):
            return candidate, "常见目录"
    return None, ""


def find_binary(name):
    """按优先级找 yt-dlp / ffmpeg：
    本程序下载的 → 程序旁边 → 注册表 / PATH / 常见目录 → 旧的 Downloads\\tools。
    找到就记下来源，界面上会写明「复用了系统已有的」。"""
    if name in _BIN_CACHE:
        return _BIN_CACHE[name] or None
    exe = name + ".exe"
    for folder in (BIN_DIR, APP_DIR, os.path.join(APP_DIR, "bin")):
        path = os.path.join(folder, exe)
        if _works(path, name):
            _BIN_CACHE[name] = path
            BIN_SOURCE[name] = "内置"
            return path
    path, source = _system_binary(name)
    if path:
        _BIN_CACHE[name] = path
        BIN_SOURCE[name] = source
        return path
    path = os.path.join(LEGACY_BIN, exe)
    if _works(path, name):
        _BIN_CACHE[name] = path
        BIN_SOURCE[name] = "旧目录"
        return path
    _BIN_CACHE[name] = ""
    return None


def find_cookies():
    for path in COOKIE_CANDIDATES:
        if os.path.isfile(path) and os.path.getsize(path) > 30:
            return path
    return None


# ---------------------------------------------------------------- bootstrap
PREP = {
    "needed": False,
    "done": False,
    "stage": "",
    "pct": 0,
    "error": "",
}
_prep_lock = threading.Lock()


def _set_prep(**kw):
    with _prep_lock:
        PREP.update(kw)


_CURL = None


def _curl_path():
    """系统自带的 curl.exe —— 走 Windows 证书库，避免 PyInstaller 版 OpenSSL
    找不到中间证书时抛 CERTIFICATE_VERIFY_FAILED。"""
    global _CURL
    if _CURL is None:
        for cand in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"),
                                  "System32", "curl.exe"),
                     shutil.which("curl.exe")):
            if cand and os.path.isfile(cand):
                _CURL = cand
                break
        else:
            _CURL = ""
    return _CURL


def _curl_download(url, dest, label="", referer="", ua=None):
    curl = _curl_path()
    if not curl:
        return False
    tmp = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    cmd = [curl, "-L", "--fail", "--silent", "--show-error", "--retry", "3",
           "--connect-timeout", "20", "--max-time", "3600", "--speed-limit", "1024",
           "--speed-time", "60", "-o", tmp, url]
    if referer: cmd += ["-H", "Referer: " + referer]
    if ua: cmd += ["-H", "User-Agent: " + ua]
    if run_live(cmd, timeout=3700) != 0:
        return False
    if not os.path.isfile(tmp) or not os.path.getsize(tmp):
        return False
    os.replace(tmp, dest)
    return True

def _download(url, dest, label):
    if _curl_download(url, dest, label):
        return
    # Verified HTTPS only; never bypass certificate failures.
    tmp = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "MediaDL/" + APP_VERSION})
    ctx = ssl.create_default_context()
    with urllib.request.urlopen(req, timeout=60, context=ctx) as resp, open(tmp, "wb") as fh:
        total = int(resp.headers.get("Content-Length") or 0)
        got = 0
        last = 0.0
        while True:
            chunk = resp.read(262144)
            if not chunk:
                break
            fh.write(chunk)
            got += len(chunk)
            if total:
                pct = int(got * 100 / total)
                now = time.monotonic()
                if pct != last and now - last > 0.4:
                    last = now
                    _set_prep(stage="%s %d%%" % (label, pct), pct=pct)
    if total and got != total:
        raise OSError("下载不完整，请重试")
    os.replace(tmp, dest)


def _boot_log(msg):
    try:
        JOB.log(msg)
    except Exception:
        pass


def ensure_binaries():
    """首次运行准备 yt-dlp / ffmpeg：系统里已经有就直接复用，只补缺的那一个。"""
    _BIN_CACHE.clear()
    need_yt = find_binary("yt-dlp") is None
    need_ff = find_binary("ffmpeg") is None
    if not (need_yt or need_ff):
        for name in ("yt-dlp", "ffmpeg"):
            path = find_binary(name)
            _boot_log("复用已安装的 %s（来源：%s）→ %s" % (name, BIN_SOURCE.get(name, "未知"), path))
        _set_prep(needed=False, done=True)
        return
    for name in ("yt-dlp", "ffmpeg"):
        if find_binary(name):
            _boot_log("复用已安装的 %s（来源：%s）→ %s" % (name, BIN_SOURCE.get(name, "未知"), find_binary(name)))
        else:
            _boot_log("没找到 %s，开始下载" % name)
    _set_prep(needed=True, stage="准备下载引擎…", pct=0)
    try:
        os.makedirs(BIN_DIR, exist_ok=True)
        if need_yt:
            _set_prep(stage="下载 yt-dlp…", pct=0)
            staged = os.path.join(BIN_DIR, "yt-dlp.new.exe")
            _download(YTDLP_URL, staged, "yt-dlp")
            verify_download(staged, "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS", "yt-dlp.exe")
            if not _works(staged, "yt-dlp"):
                raise OSError("yt-dlp 验证失败")
            os.replace(staged, os.path.join(BIN_DIR, "yt-dlp.exe"))
        if need_ff:
            _set_prep(stage="下载 ffmpeg（约 120 MB，只需一次）…", pct=0)
            archive = os.path.join(BIN_DIR, "ffmpeg.zip")
            _download(FFMPEG_URL, archive, "ffmpeg")
            verify_download(archive, FFMPEG_URL + ".sha256", "ffmpeg-release-essentials.zip")
            _set_prep(stage="解压 ffmpeg…", pct=99)
            with zipfile.ZipFile(archive) as zf:
                target = None
                for name in zf.namelist():
                    if name.replace("\\", "/").endswith("/bin/ffmpeg.exe"):
                        target = name
                        break
                if not target:
                    raise RuntimeError("zip 里没找到 bin/ffmpeg.exe")
                with zf.open(target) as src, open(os.path.join(BIN_DIR, "ffmpeg.new.exe"), "wb") as dst:
                    shutil.copyfileobj(src, dst)
            staged = os.path.join(BIN_DIR, "ffmpeg.new.exe")
            if not _works(staged, "ffmpeg"):
                raise OSError("ffmpeg 验证失败")
            os.replace(staged, os.path.join(BIN_DIR, "ffmpeg.exe"))
            try:
                os.remove(archive)
            except Exception:
                pass
        _BIN_CACHE.clear()
        for name in ("yt-dlp", "ffmpeg"):
            find_binary(name)
        _set_prep(needed=True, done=True, stage="准备完成", pct=100)
    except Exception as exc:
        _set_prep(error="准备失败: %s" % exc, stage="失败")


# ---------------------------------------------------------------- job state
class Job:
    _PCT = re.compile(r"\[download\]\s+([\d.]+)%")
    _STAGE = re.compile(r"^\[(Merger|ExtractAudio|VideoConvertor|VideoRemuxer|"
                        r"FixupM4a|FixupM3u8|Metadata|EmbedSubtitle)\]")

    def __init__(self):
        self.lock = threading.Lock()
        self.status = "idle"
        self.logs = []
        self.total = 0
        self.ok = 0
        self.fail = 0
        self.current = ""
        self.mode = "audio"
        self.progress = -1.0
        self.stage = ""
        self.failed_urls = []
        self.results = []

    def log(self, msg):
        text = str(msg)
        if self._PCT.search(text):
            # yt-dlp 的百分比进度行每秒好几条，只更新进度，不写进日志
            self.track(text)
            return
        stamp = time.strftime("%H:%M:%S")
        with self.lock:
            self.logs.append("[%s] %s" % (stamp, text))
            if len(self.logs) > 800:
                del self.logs[:200]
        self.track(text)

    def track(self, msg):
        """从 yt-dlp 的进度行里抓百分比和后处理阶段。"""
        text = (msg or "").strip()
        hit = self._PCT.search(text)
        if hit:
            try:
                self.progress = max(0.0, min(100.0, float(hit.group(1))))
            except ValueError:
                pass
            return
        hit = self._STAGE.match(text)
        if hit:
            self.stage = hit.group(1)
            self.progress = 100.0

    def snapshot(self):
        with self.lock:
            return {
                "status": self.status,
                "logs": self.logs[-400:],
                "total": self.total,
                "ok": self.ok,
                "fail": self.fail,
                "current": self.current,
                "mode": self.mode,
                "progress": self.progress,
                "stage": self.stage,
                "failed_urls": list(self.failed_urls),
                "results": list(self.results),
            }


JOB = Job()


# ---------------------------------------------------------------- download
def safe_name(text, limit=110):
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text or "")
    text = re.sub(r"\s+", " ", text).strip().strip(".").strip()
    text = (text[:limit] or "audio").rstrip(" .")
    if re.match(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", text, re.I):
        text = "_" + text
    return text


def unique_path(path):
    if not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(path)
    i = 1
    while os.path.exists("%s (%d)%s" % (stem, i, ext)):
        i += 1
    return "%s (%d)%s" % (stem, i, ext)


def publish_audio(source, target):
    def rename_to_available(path):
        # Windows rename refuses to overwrite a file created after unique_path().
        while True:
            candidate = unique_path(target)
            try:
                os.rename(path, candidate)
            except FileExistsError:
                continue
            return candidate

    try:
        return rename_to_available(source)
    except OSError as exc:
        if exc.errno != errno.EXDEV and getattr(exc, "winerror", None) != 17:
            raise

    staged = None
    try:
        with tempfile.NamedTemporaryFile(dir=os.path.dirname(target), prefix=".audiodl-",
                                         suffix=".part", delete=False) as dst:
            staged = dst.name
            with open(source, "rb") as src:
                shutil.copyfileobj(src, dst)
        result = rename_to_available(staged)
        staged = None
    finally:
        if staged is not None:
            os.remove(staged)
    try:
        os.remove(source)
    except OSError as exc:
        JOB.log("文件已保存，清理缓存失败: %s" % exc)
    return result


def newest_file(folder, ext):
    best, best_t = None, -1.0
    try:
        for name in os.listdir(folder):
            if not name.lower().endswith(ext):
                continue
            full = os.path.join(folder, name)
            mtime = os.path.getmtime(full)
            if mtime > best_t:
                best, best_t = full, mtime
    except Exception:
        return None
    return best


def tmp_dir(sub=""):
    path = os.path.join(DATA_DIR, "_tmp", sub) if sub else os.path.join(DATA_DIR, "_tmp")
    os.makedirs(path, exist_ok=True)
    return path


def fresh_dir(sub):
    # Stable per-URL cache on the destination volume enables retry/resume.
    options = getattr(_TASK, "options", SETTINGS)
    key = hashlib.sha256((sub + getattr(_TASK, "url", "")).encode()).hexdigest()[:20]
    path = os.path.join(options["outdir"], ".mediadl-cache", key)
    os.makedirs(path, exist_ok=True)
    return path


def run_live(cmd, timeout=2400, capture=None):
    """Drain output independently; a silent child cannot defeat the deadline."""
    if _CANCEL.is_set():
        return 130
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=ENV, text=True, encoding="utf-8", errors="replace", creationflags=CREATE_NO_WINDOW)
    except Exception as exc:
        JOB.log("启动失败: %s" % exc)
        return 1
    with _PROC_LOCK: _PROCS.add(proc)
    lines = queue.Queue()
    def read():
        try:
            for line in proc.stdout: lines.put(line.rstrip())
        finally:
            lines.put(None)
            proc.stdout.close()
    reader = threading.Thread(target=read, daemon=True)
    reader.start()
    last = time.monotonic()
    ended = False
    try:
        while not ended or proc.poll() is None:
            if _CANCEL.is_set() or time.monotonic() - last > timeout:
                kill_tree(proc)
                JOB.log("已取消" if _CANCEL.is_set() else "长时间无进展，已终止；可以重试")
                return 130 if _CANCEL.is_set() else 124
            try: line = lines.get(timeout=0.1)
            except queue.Empty: continue
            if line is None: ended = True
            elif line:
                last = time.monotonic()
                if capture is not None: capture.append(line)
                else: JOB.log(line[:500])
        return proc.wait()
    finally:
        with _PROC_LOCK: _PROCS.discard(proc)

def cookie_args(url):
    if "bilibili" not in url and "b23.tv" not in url:
        return []
    path = find_cookies()
    return ["--cookies", path] if path else []


def get_title(url):
    lines = []
    cmd = engine_args() + ["--quiet", "--print", "%(title)s", "--no-playlist", "--encoding", "utf-8"] + cookie_args(url) + [url]
    return lines[-1] if run_live(cmd, timeout=180, capture=lines) == 0 and lines else ""


def get_direct(url):
    lines = []
    cmd = engine_args() + ["-f", "bestaudio/best", "-g", "--no-playlist", "--encoding", "utf-8"] + cookie_args(url) + [url]
    if run_live(cmd, timeout=180, capture=lines) == 0:
        return next((line for line in lines if line.startswith("http")), None)
    return None

def http_download(url, dest, referer="", timeout=1800):
    """下载直链：优先 curl.exe（证书/防盗链都更稳），失败回退 urllib。返回字节数或 0。"""
    headers = {
        "User-Agent": UA_BROWSER,
        "Accept": "*/*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    }
    if referer:
        headers["Referer"] = referer
    tmp = dest + ".part"
    if _curl_download(url, dest, "", referer=referer, ua=UA_BROWSER):
        size = os.path.getsize(dest)
        JOB.log("  下载完成 %.1f MB" % (size / 1048576.0))
        return size
    try:
        req = urllib.request.Request(url, headers=headers)
        ctx = ssl.create_default_context()
        started = time.monotonic()
        with urllib.request.urlopen(req, timeout=60, context=ctx) as resp, open(tmp, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or 0)
            got = 0
            last_pct = -1
            while True:
                chunk = resp.read(262144)
                if not chunk:
                    break
                fh.write(chunk)
                got += len(chunk)
                if _CANCEL.is_set():
                    raise OSError("已取消")
                if time.monotonic() - started > timeout:
                    raise TimeoutError("下载超时")
                if total:
                    pct = int(got * 100 / total)
                    if pct != last_pct and pct % 10 == 0:
                        last_pct = pct
                        JOB.log("  下载中 %d%%" % pct)
        if total and got != total:
            raise OSError("下载不完整")
        os.replace(tmp, dest)
        return os.path.getsize(dest)
    except Exception as exc:
        JOB.log("  http 下载失败: %s" % exc)
        try:
            if os.path.exists(tmp):
                os.remove(tmp)
        except Exception:
            pass
        return 0


def ffmpeg_codec(fmt):
    if fmt == "mp3":
        return ["-c:a", "libmp3lame", "-q:a", "0"]
    return ["-c:a", "pcm_s16le", "-ar", "44100"]


def dl_with_ytdlp(url, target, fmt, tag="audio"):
    ytdlp = find_binary("yt-dlp")
    ffmpeg = find_binary("ffmpeg")
    if not ytdlp:
        JOB.log("缺少 yt-dlp")
        return None
    work = fresh_dir(tag)
    cmd = engine_args() + ["-x", "--audio-format", fmt, "--audio-quality", "0",
           "--no-playlist", "--no-mtime", "--encoding", "utf-8",
           "--newline", "--progress"]
    if ffmpeg:
        cmd += ["--ffmpeg-location", os.path.dirname(ffmpeg)]
    cmd += cookie_args(url)
    cmd += ["-o", os.path.join(work, "%(title)s.%(ext)s"), url]
    if run_live(cmd) != 0:
        return None
    produced = newest_file(work, "." + fmt)
    if not produced:
        JOB.log("没找到输出文件")
        return None
    try:
        return publish_audio(produced, target)
    except Exception as exc:
        JOB.log("移动文件失败: %s" % exc)
        return None


VIDEO_EXTS = (".mp4", ".mkv", ".webm", ".flv", ".ts", ".mov")


def dl_video(url, outdir, quality="best", container="mp4", tag="video"):
    """下载视频并保留原声轨（bv+ba 合并），画质由 quality 决定。"""
    ytdlp = find_binary("yt-dlp")
    ffmpeg = find_binary("ffmpeg")
    if not ytdlp:
        JOB.log("缺少 yt-dlp")
        return None
    if not ffmpeg:
        JOB.log("缺少 ffmpeg，视频和音轨没法合并")
        return None
    vfmt = VIDEO_QUALITIES.get(quality) or VIDEO_QUALITIES["best"]
    if container not in VIDEO_CONTAINERS:
        container = "mp4"
    work = fresh_dir(tag)
    cmd = engine_args() + ["-f", vfmt, "--merge-output-format", container, "--remux-video", container,
           "--no-playlist", "--no-mtime", "--encoding", "utf-8",
           "--newline", "--progress",
           "--ffmpeg-location", os.path.dirname(ffmpeg)]
    if container == "mp4":
        # av1/opus 塞进 mp4，Windows 自带播放器和很多剪辑软件直接黑屏没声音。
        # h264 + aac 排前面，实在没有才退回别的编码。
        cmd += ["-S", "vcodec:h264,acodec:aac"]
    cmd += cookie_args(url)
    cmd += ["-o", os.path.join(work, "%(title)s.%(ext)s"), url]
    JOB.log("画质: %s" % (quality if quality in VIDEO_QUALITIES else "best"))
    if run_live(cmd) != 0:
        return None
    produced = newest_file(work, "." + container)
    if not produced:
        JOB.log("输出未符合所选容器；请尝试 MKV。不会将其他格式冒充成功。")
    if not produced:
        JOB.log("没找到输出文件")
        return None
    try:
        return publish_audio(produced, os.path.join(outdir, os.path.basename(produced)))
    except Exception as exc:
        JOB.log("移动文件失败: %s" % exc)
        return None


def dl_bilibili(url, outdir, fmt):
    """B站 CDN 节点有好有坏（部分节点对海外 IP 返回 567），所以要换节点重试。"""
    ffmpeg = find_binary("ffmpeg")
    title = get_title(url)
    base = safe_name(title or "bilibili")
    target = os.path.join(outdir, base + "." + fmt)
    work = fresh_dir("bili")
    raw = os.path.join(work, "bili_src.m4a")
    for attempt in range(1, 7):
        if not ffmpeg:
            break
        direct = get_direct(url)
        if not direct:
            JOB.log("第 %d 次：取不到直链，重试" % attempt)
            continue
        host = ""
        try:
            host = direct.split("//", 1)[1].split("/", 1)[0]
        except Exception:
            pass
        JOB.log("B站：直链下载（第 %d 次，节点 %s）" % (attempt, host))
        size = http_download(direct, raw, referer="https://www.bilibili.com/")
        if size > 1024:
            out = os.path.join(work, "converted." + fmt)
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                   "-i", raw] + ffmpeg_codec(fmt) + [out]
            if run_live(cmd) == 0 and os.path.exists(out):
                try:
                    os.remove(raw)
                except Exception:
                    pass
                return publish_audio(out, target)
        if _CANCEL.is_set():
            return None
        JOB.log("  这个节点不行（567/超时），换下一个")
    JOB.log("直链都不行，回退 yt-dlp")
    return dl_with_ytdlp(url, target, fmt, tag="bili_fallback")


def download_one(url, mode="audio"):
    options = getattr(_TASK, "options", SETTINGS)
    _TASK.url = url
    outdir = options["outdir"]
    fmt = options.get("fmt", "wav")
    JOB.log("—" * 40)
    JOB.log("处理: " + url)
    if mode == "video":
        return dl_video(url, outdir, options.get("quality", "best"),
                        options.get("container", "mp4"))
    if "bilibili.com" in url or "b23.tv" in url:
        return dl_bilibili(url, outdir, fmt)
    return dl_with_ytdlp(url, os.path.join(outdir, safe_name(get_title(url) or "audio") + "." + fmt), fmt)


def worker(urls, mode="audio", options=None):
    _TASK.options = dict(options or SETTINGS)
    JOB.failed_urls = []
    JOB.results = []
    persist_job(urls, mode, _TASK.options)
    JOB.total = len(urls)
    JOB.ok = 0
    JOB.fail = 0
    JOB.mode = mode if mode in ("audio", "video") else "audio"
    JOB.progress = -1.0
    JOB.stage = ""
    JOB.status = "running"
    JOB.log("开始任务，共 %d 条（%s）" % (len(urls), "视频" if mode == "video" else "音频"))
    for idx, url in enumerate(urls, 1):
        if _CANCEL.is_set():
            JOB.failed_urls.extend(urls[idx-1:])
            break
        JOB.current = "%d/%d" % (idx, len(urls))
        JOB.progress = -1.0
        JOB.stage = ""
        try:
            got = download_one(url, mode)
        except Exception as exc:
            JOB.log("异常: %s" % exc)
            got = None
        if got:
            JOB.ok += 1
            JOB.results.append({"url": url, "path": got})
            JOB.log("完成 [%d/%d] %s" % (idx, len(urls), os.path.basename(got)))
        else:
            JOB.fail += 1
            JOB.failed_urls.append(url)
            JOB.log("失败 [%d/%d] %s" % (idx, len(urls), url))
        persist_job(JOB.failed_urls + urls[idx:], mode, _TASK.options)
    JOB.current = ""
    JOB.fail = len(JOB.failed_urls)
    persist_job(JOB.failed_urls, mode, _TASK.options)
    JOB.status = "cancelled" if _CANCEL.is_set() else "done"
    JOB.log("全部结束：成功 %d，失败 %d" % (JOB.ok, JOB.fail))


# ---------------------------------------------------------------- folder picker
def pick_folder():
    # 后台进程没有前台权，FolderBrowserDialog 默认会开在别的窗口后面。
    # 先挂一个 1x1 的 TopMost 伪窗口当 owner，再把前台权抢过来，对话框才会出现在最前面。
    ps = "\n".join([
        "$ErrorActionPreference = 'Stop'",
        "Add-Type -AssemblyName System.Windows.Forms | Out-Null",
        "Add-Type -AssemblyName System.Drawing | Out-Null",
        "Add-Type -Namespace Native -Name Win -MemberDefinition "
        "'[DllImport(\"user32.dll\")] public static extern bool SetForegroundWindow(IntPtr hWnd); "
        "[DllImport(\"user32.dll\")] public static extern bool BringWindowToTop(IntPtr hWnd);'",
        "$owner = New-Object System.Windows.Forms.Form",
        "$owner.Text = 'MediaDL'",
        "$owner.StartPosition = 'CenterScreen'",
        "$owner.ClientSize = New-Object System.Drawing.Size(240, 1)",
        "$owner.FormBorderStyle = 'None'",
        "$owner.ShowInTaskbar = $false",
        "$owner.TopMost = $true",
        "$owner.Show()",
        "[System.Windows.Forms.Application]::DoEvents()",
        "[Native.Win]::BringWindowToTop($owner.Handle) | Out-Null",
        "[Native.Win]::SetForegroundWindow($owner.Handle) | Out-Null",
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog",
        "$d.Description = 'Choose the folder to save downloads'",
        "$d.ShowNewFolderButton = $true",
        "$r = $d.ShowDialog($owner)",
        "$owner.Close()",
        "if ($r -ne 'OK') { exit 2 }",
        "$bytes = [Text.Encoding]::UTF8.GetBytes($d.SelectedPath)",
        "[Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)",
    ])
    enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(["powershell", "-NoProfile", "-STA", "-EncodedCommand", enc],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=CREATE_NO_WINDOW, timeout=180)
    if result.returncode == 2:
        return None
    if result.returncode != 0:
        detail = (result.stderr or b"").decode("utf-8", "replace").strip()
        detail = " ".join(detail.split())[:180]
        raise OSError("目录选择器退出，代码 %d%s"
                      % (result.returncode, ("：" + detail) if detail else ""))
    path = result.stdout.decode("utf-8-sig")
    if not path:
        raise ValueError("目录选择器返回了空路径")
    return path


# ---------------------------------------------------------------- bilibili login
BROWSER_CANDIDATES = [
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    os.path.join(os.environ.get("LOCALAPPDATA") or "", r"Microsoft\Edge\Application\msedge.exe"),
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    os.path.join(os.environ.get("LOCALAPPDATA") or "", r"Google\Chrome\Application\chrome.exe"),
]
LOGIN_PORT = 9333
LOGIN = {"open": False, "proc": None, "profile": "", "busy": False,
         "saved": False, "count": 0, "error": "", "hint": ""}
_login_lock = threading.Lock()


def find_browser():
    for path in BROWSER_CANDIDATES:
        if path and os.path.isfile(path):
            return path
    return None


def _ws_connect(port):
    """Open a raw WebSocket to the CDP browser endpoint."""
    with urllib.request.urlopen("http://127.0.0.1:%d/json/version" % port, timeout=10) as resp:
        info = json.loads(resp.read().decode("utf-8"))
    ws_url = info.get("webSocketDebuggerUrl")
    if not ws_url:
        raise RuntimeError("CDP 没给出调试地址")
    rest = ws_url.split("//", 1)[1]
    host_port, _, path = rest.partition("/")
    sock = socket.create_connection(("127.0.0.1", port), timeout=20)
    key = base64.b64encode(os.urandom(16)).decode()
    req = ("GET /%s HTTP/1.1\r\nHost: %s\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           "Sec-WebSocket-Key: %s\r\nSec-WebSocket-Version: 13\r\n\r\n" % (path, host_port, key))
    sock.sendall(req.encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise RuntimeError("WS 握手无响应")
        buf += chunk
    head, _, rest2 = buf.partition(b"\r\n\r\n")
    if b"101" not in head.split(b"\r\n")[0]:
        raise RuntimeError("WS 握手失败")
    return sock, rest2


def _ws_send(sock, obj):
    data = json.dumps(obj).encode("utf-8")
    n = len(data)
    header = bytearray([0x81])
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header += struct.pack(">H", n)
    else:
        header.append(0x80 | 127)
        header += struct.pack(">Q", n)
    mask = os.urandom(4)
    header += mask
    sock.sendall(bytes(header) + bytes(b ^ mask[i & 3] for i, b in enumerate(data)))


def _ws_read(sock, buf):
    def need(n):
        nonlocal buf
        while len(buf) < n:
            chunk = sock.recv(65536)
            if not chunk:
                raise RuntimeError("WS 断开")
            buf += chunk

    need(2)
    b0, b1 = buf[0], buf[1]
    opcode = b0 & 0x0F
    masked = b1 & 0x80
    length = b1 & 0x7F
    idx = 2
    if length == 126:
        need(4)
        length = struct.unpack(">H", buf[2:4])[0]
        idx = 4
    elif length == 127:
        need(10)
        length = struct.unpack(">Q", buf[2:10])[0]
        idx = 10
    if masked:
        need(idx + 4)
        mask = buf[idx:idx + 4]
        idx += 4
    need(idx + length)
    payload = buf[idx:idx + length]
    buf = buf[idx + length:]
    if masked:
        payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
    return opcode, payload, buf


def cdp_cookies(port):
    sock, buf = _ws_connect(port)
    try:
        _ws_send(sock, {"id": 1, "method": "Storage.getCookies", "params": {}})
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            opcode, payload, buf = _ws_read(sock, buf)
            if opcode != 0x1:
                continue
            try:
                msg = json.loads(payload.decode("utf-8", "replace"))
            except Exception:
                continue
            if msg.get("id") == 1:
                return (msg.get("result") or {}).get("cookies") or []
        raise RuntimeError("取 cookie 超时")
    finally:
        try:
            sock.close()
        except Exception:
            pass


def write_netscape(cookies, path):
    keep = [c for c in cookies if "bilibili" in (c.get("domain") or "").lower()]
    if not keep:
        return 0
    now = int(time.time())
    lines = ["# Netscape HTTP Cookie File", "# exported by MediaDL", ""]
    for c in keep:
        name = c.get("name") or ""
        if not name:
            continue
        dom = c.get("domain") or ""
        exp = int(c.get("expires") or 0)
        if exp <= 0:
            exp = now + 7 * 86400
        lines.append("\t".join([
            dom,
            "TRUE" if dom.startswith(".") else "FALSE",
            c.get("path") or "/",
            "TRUE" if c.get("secure") else "FALSE",
            str(exp), name, c.get("value") or "",
        ]))
    with open(path, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(lines) + "\n")
    return len(keep)


def bili_login_start():
    with _login_lock:
        if LOGIN["open"]:
            return {"ok": True, "hint": LOGIN["hint"]}
        browser = find_browser()
        if not browser:
            return {"ok": False, "error": "这台电脑上没找到 Edge 或 Chrome"}
        profile = os.path.join(DATA_DIR, "bili_profile")
        try:
            os.makedirs(profile, exist_ok=True)
        except Exception as exc:
            return {"ok": False, "error": "建不了登录目录: %s" % exc}
        cmd = [browser, "--user-data-dir=" + profile,
               "--remote-debugging-port=%d" % LOGIN_PORT,
               "--no-first-run", "--no-default-browser-check", "--lang=zh-CN",
               "https://passport.bilibili.com/login"]
        try:
            proc = subprocess.Popen(cmd, creationflags=CREATE_NO_WINDOW)
        except Exception as exc:
            return {"ok": False, "error": "启动浏览器失败: %s" % exc}
        LOGIN.update({"open": True, "proc": proc, "profile": profile, "saved": False,
                      "count": 0, "error": "",
                      "hint": "在弹出的窗口里登录 B站，登录完成后回到本页点「保存登录信息」"})
        return {"ok": True, "hint": LOGIN["hint"]}


def bili_login_save():
    with _login_lock:
        if not LOGIN["open"]:
            return {"ok": False, "error": "还没开始登录"}
        LOGIN["busy"] = True
    try:
        cookies = cdp_cookies(LOGIN_PORT)
        # 必须真的拿到了登录态，否则不覆盖已有文件
        session = [c for c in cookies
                   if (c.get("name") or "") == "SESSDATA" and (c.get("value") or "").strip()]
        if not session:
            LOGIN.update({"error": "还没检测到登录状态，先在弹出窗口里登录 B站 再来保存", "hint": ""})
            return {"ok": False, "error": LOGIN["error"]}
        target = os.path.join(DATA_DIR, "bilibili_cookies.txt")
        n = write_netscape(cookies, target)
        if n <= 0:
            LOGIN.update({"error": "没抓到 B站 cookie，确认登录成功了？", "hint": ""})
            return {"ok": False, "error": LOGIN["error"]}
        LOGIN.update({"saved": True, "count": n, "error": "",
                      "hint": "已保存 %d 条 cookie，现在可以关掉登录窗口了" % n})
        bili_login_close()
        return {"ok": True, "count": n}
    except Exception as exc:
        LOGIN.update({"error": "保存失败: %s" % exc})
        return {"ok": False, "error": LOGIN["error"]}
    finally:
        LOGIN["busy"] = False


def bili_login_close():
    with _login_lock:
        proc = LOGIN.get("proc")
        LOGIN.update({"open": False, "proc": None})
    if proc is None:
        return
    try:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=20)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass


# ---------------------------------------------------------------- HTTP
class Handler(BaseHTTPRequestHandler):
    server_version = "MediaDL/" + APP_VERSION

    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json(self, obj, code=200):
        self._send(code, json.dumps(obj, ensure_ascii=False))

    def do_GET(self):
        if not self._trusted(): return self._json({"error": "Forbidden"}, 403)
        touch_page()
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif self.path == "/api/state":
            state = {"outdir": SETTINGS["outdir"],
                     "fmt": SETTINGS.get("fmt", "wav"),
                     "quality": SETTINGS.get("quality", "best"),
                     "container": SETTINGS.get("container", "mp4")}
            state.update(JOB.snapshot())
            state["prep"] = dict(PREP)
            state["engine"] = {
                "ytdlp": find_binary("yt-dlp") or "",
                "ffmpeg": find_binary("ffmpeg") or "",
                "source": dict(BIN_SOURCE),
            }
            state["app"] = APP_NAME
            state["version"] = APP_VERSION
            state["cookies"] = bool(find_cookies())
            if LOGIN["open"] and LOGIN.get("proc") and LOGIN["proc"].poll() is not None:
                LOGIN.update(open=False, proc=None)
            state["login"] = {k: LOGIN[k] for k in ("open", "busy", "saved", "count", "error", "hint")}
            self._json(state)
        elif self.path == "/api/ping":
            self._json({"app": APP_NAME, "version": APP_VERSION})
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def _trusted(self):
        host = self.headers.get("Host", "")
        expected = "127.0.0.1:%d" % self.server.server_port
        origin = self.headers.get("Origin")
        return host == expected and (not origin or origin == "http://" + expected)

    def do_POST(self):
        if not self._trusted(): return self._json({"error": "Forbidden"}, 403)
        if self.path == "/api/bye":
            touch_page(bye=True)
            return self._json({"ok": True})
        touch_page()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if length < 0 or length > 1048576:
                return self._json({"error": "Request too large"}, 413)
            payload = json.loads(self.rfile.read(length) or b"{}")
            if not isinstance(payload, dict): raise ValueError("object required")
        except Exception:
            return self._json({"error": "Invalid JSON"}, 400)

        if self.path == "/api/start":
            raw = payload.get("urls", [])
            if not isinstance(raw, list) or len(raw) > 200 or any(not isinstance(u, str) for u in raw):
                return self._json({"error": "Invalid URLs"}, 400)
            urls = list(dict.fromkeys(u.strip() for u in raw if u.strip()))
            if any(urlsplit(u).scheme not in ("http", "https") or not urlsplit(u).netloc for u in urls):
                return self._json({"error": "Only HTTP(S) URLs are supported"}, 400)
            if not urls:
                return self._json({"ok": False, "error": "没有链接"}, 400)
            if JOB.status == "running":
                return self._json({"ok": False, "error": "上一批还在跑"}, 409)
            if not find_binary("yt-dlp"):
                return self._json({"ok": False, "error": "下载引擎还没准备好"}, 409)
            fmt = payload.get("fmt") or SETTINGS.get("fmt", "wav")
            if fmt not in AUDIO_FORMATS:
                fmt = "wav"
            mode = payload.get("mode") or "audio"
            if mode not in ("audio", "video"):
                mode = "audio"
            quality = payload.get("quality") or SETTINGS.get("quality", "best")
            if not isinstance(quality, str) or quality not in VIDEO_QUALITIES:
                quality = "best"
            container = payload.get("container") or SETTINGS.get("container", "mp4")
            if container not in VIDEO_CONTAINERS:
                container = "mp4"
            if mode == "video" and not find_binary("ffmpeg"):
                return self._json({"ok": False, "error": "视频要合并音轨，ffmpeg 还没准备好"}, 409)
            with _START_LOCK:
                if JOB.status == "running" or _REPAIR_LOCK.locked():
                    return self._json({"error": "已有任务正在运行"}, 409)
                JOB.status = "running"
                _CANCEL.clear()
            try:
                if not find_binary("ffmpeg"): raise OSError("ffmpeg 未准备好，请修复引擎")
                with tempfile.TemporaryFile(dir=SETTINGS["outdir"]): pass
                if shutil.disk_usage(SETTINGS["outdir"]).free < 100 * 1024**2:
                    raise OSError("目标磁盘可用空间不足 100 MiB")
                save_settings(fmt=fmt, quality=quality, container=container)
            except OSError as exc:
                JOB.status = "idle"
                return self._json({"ok": False, "error": "启动失败: %s" % exc}, 500)
            threading.Thread(target=worker, args=(urls, mode, dict(SETTINGS)), daemon=True).start()
            return self._json({"ok": True, "count": len(urls), "mode": mode})

        if self.path == "/api/cancel":
            cancel_job()
            return self._json({"ok": True})
        if self.path == "/api/open":
            os.startfile(SETTINGS["outdir"])
            return self._json({"ok": True})
        if self.path == "/api/clean":
            if LOGIN["open"] or JOB.status == "running":
                return self._json({"error": "请先关闭登录窗口并等待任务结束"}, 409)
            root = os.path.realpath(os.path.join(DATA_DIR, "bili_profile"))
            try:
                for rel in ("Default/Cache", "Default/Code Cache", "Default/GPUCache", "ShaderCache", "GrShaderCache"):
                    target = os.path.realpath(os.path.join(root, rel))
                    if os.path.commonpath([root, target]) != root: raise OSError("Unsafe cache path")
                    if os.path.isdir(target): shutil.rmtree(target)
            except OSError as exc: return self._json({"error": str(exc)}, 409)
            return self._json({"ok": True})
        if self.path in ("/api/repair", "/api/update"):
            with _START_LOCK:
                if JOB.status == "running" or not _REPAIR_LOCK.acquire(False):
                    return self._json({"error": "Busy"}, 409)
            _CANCEL.clear()
            threading.Thread(target=repair_engines, args=(self.path == "/api/update",), daemon=True).start()
            return self._json({"ok": True})
        if self.path in ("/api/pick", "/api/outdir"):
            if JOB.status == "running": return self._json({"error": "Busy"}, 409)
            if self.path == "/api/pick":
                try:
                    path = pick_folder()
                except subprocess.TimeoutExpired:
                    return self._json({"ok": False, "error": "选择文件夹超时，请重试"}, 408)
                except (OSError, ValueError) as exc:
                    return self._json({"ok": False, "error": "读取所选目录失败: %s" % exc}, 500)
                if path is None:
                    return self._json({"ok": False, "cancelled": True, "error": "没有选择文件夹"})
            else:
                path = (payload.get("outdir") or "").strip().strip('"')
                if not path:
                    return self._json({"ok": False, "error": "路径为空"}, 400)
                path = os.path.abspath(os.path.expandvars(os.path.expanduser(path)))
            if not os.path.isdir(path):
                return self._json({"ok": False, "error": "目录不存在: " + path}, 400)
            try:
                save_settings(outdir=path)
            except OSError as exc:
                return self._json({"ok": False, "error": "保存设置失败: %s" % exc}, 500)
            return self._json({"ok": True, "outdir": path})

        if self.path == "/api/login/start":
            return self._json(bili_login_start())

        if self.path == "/api/login/save":
            return self._json(bili_login_save())

        if self.path == "/api/login/close":
            bili_login_close()
            return self._json({"ok": True})

        if self.path == "/api/quit":
            self._json({"ok": True})
            threading.Thread(target=_shutdown, args=(self.server,), daemon=True).start()
            return

        self._send(404, "not found", "text/plain; charset=utf-8")


def _shutdown(srv):
    cancel_job()
    bili_login_close()
    time.sleep(0.3)
    srv.shutdown()


_CANCEL = threading.Event()
_PROC_LOCK = threading.Lock()
_PROCS = set()
_START_LOCK = threading.Lock()
_REPAIR_LOCK = threading.Lock()
_TASK = threading.local()
_MUTEX = None


def kill_tree(proc):
    if proc.poll() is None:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                       capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=15)
        try: proc.wait(timeout=5)
        except subprocess.TimeoutExpired: proc.kill()


def cancel_job():
    _CANCEL.set()
    with _PROC_LOCK: processes = list(_PROCS)
    for proc in processes:
        try: kill_tree(proc)
        except OSError: pass


def engine_args():
    cmd = [find_binary("yt-dlp"), "--ignore-config", "--no-plugin-dirs",
           "--socket-timeout", "30", "--retries", "3", "--fragment-retries", "3"]
    node = shutil.which("node")
    if node: cmd += ["--js-runtimes", "node:" + node]
    return cmd


def verify_download(path, checksum_url, filename):
    checksum_file = path + ".sha256"
    _download(checksum_url, checksum_file, "校验文件")
    with open(checksum_file, encoding="utf-8-sig") as fh:
        lines = fh.read().splitlines()
    expected = None
    for line in lines:
        parts = line.split()
        if parts and re.fullmatch(r"[0-9a-fA-F]{64}", parts[0]):
            if (len(lines) == 1 and len(parts) == 1) or (len(parts) >= 2 and parts[-1].lstrip("*") == filename):
                expected = parts[0].lower()
                break
    with open(path, "rb") as fh: actual = hashlib.file_digest(fh, "sha256").hexdigest()
    if expected != actual: raise OSError("下载校验失败，请重试: " + filename)
    os.remove(checksum_file)


def repair_engines(update=False):
    try:
        _set_prep(needed=True, done=False, error="", stage="检查引擎…", pct=0)
        if update:
            os.makedirs(BIN_DIR, exist_ok=True)
            staged = os.path.join(BIN_DIR, "yt-dlp.new.exe")
            _download(YTDLP_URL, staged, "yt-dlp")
            verify_download(staged, "https://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS", "yt-dlp.exe")
            if not _works(staged, "yt-dlp"): raise OSError("yt-dlp 验证失败")
            os.replace(staged, os.path.join(BIN_DIR, "yt-dlp.exe"))
        ensure_binaries()
    except Exception as exc:
        _set_prep(error="准备失败: " + str(exc), done=False)
    finally:
        _REPAIR_LOCK.release()


def persist_job(pending, mode, options):
    data = {"pending": pending, "mode": mode, "options": options, "results": JOB.results}
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with tempfile.NamedTemporaryFile(mode="w", dir=DATA_DIR, encoding="utf-8", delete=False) as fh:
            json.dump(data, fh, ensure_ascii=False)
            name = fh.name
        os.replace(name, os.path.join(DATA_DIR, "last_job.json"))
    except OSError as exc: JOB.log("任务记录保存失败: " + str(exc))


def restore_job():
    try:
        with open(os.path.join(DATA_DIR, "last_job.json"), encoding="utf-8") as fh: data = json.load(fh)
        JOB.failed_urls = [u for u in data.get("pending", []) if isinstance(u, str)]
        JOB.results = data.get("results", [])
        JOB.mode = data.get("mode", "audio")
        if JOB.failed_urls: JOB.log("发现未完成任务，可点击重试；不会自动下载。")
    except (OSError, ValueError, TypeError, AttributeError): pass


def acquire_instance():
    global _MUTEX
    import ctypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    kernel.CreateMutexW.restype = ctypes.c_void_p
    # Separate isolated test data directories, but all installed launches share one lock.
    key = hashlib.sha256(os.path.normcase(os.path.abspath(DATA_DIR)).encode()).hexdigest()[:24]
    _MUTEX = kernel.CreateMutexW(None, False, "Local\\MediaDL-" + key)
    if not _MUTEX: raise ctypes.WinError(ctypes.get_last_error())
    if ctypes.get_last_error() == 183:
        for _ in range(30):
            if already_running():
                if os.environ.get("AUDIODL_NO_BROWSER") != "1":
                    webbrowser.open("http://127.0.0.1:%d/" % PORT)
                return False
            time.sleep(0.1)
        return False
    return True


# ---------------------------------------------------------------- page
PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MediaDL</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; background:#f5f6f8; color:#1f2430;
         font:14px/1.6 "Segoe UI","Microsoft YaHei",system-ui,sans-serif; }
  .wrap { max-width: 980px; margin: 26px auto 60px; padding: 0 18px; }
  .head { display:flex; align-items:center; gap:14px; margin:0 0 6px; }
  h1 { font-size:22px; margin:0; letter-spacing:.5px; }
  .lang { display:flex; gap:3px; padding:3px; background:#e9ecf3; border-radius:9px; }
  .lang-btn { padding:3px 9px; font-size:12px; border:0; background:transparent;
    color:#5b6478; border-radius:7px; cursor:pointer; font-family:inherit; }
  .lang-btn.on { background:#fff; color:#1f2430; font-weight:600;
    box-shadow:0 1px 2px rgba(20,30,60,.10); }
  .sub { color:#7a8296; margin:0 0 16px; font-size:13px; }

  .cols { display:flex; gap:14px; flex-wrap:wrap; align-items:stretch; }
  .col { flex:1 1 380px; min-width:300px; background:#fff; border:1px solid #e6e9f0;
    border-radius:14px; padding:14px 14px 16px; display:flex; flex-direction:column;
    box-shadow:0 1px 2px rgba(20,30,60,.04); }
  .col h2 { font-size:15px; margin:0 0 4px; display:flex; align-items:center; gap:8px; }
  .col h2 small { font-weight:400; font-size:12px; color:#8a93a6; }
  .col textarea { width:100%; height:150px; padding:12px; resize:vertical;
    border:1px solid #e2e6ee; border-radius:11px; background:#fbfcfe;
    font:13px/1.7 "Consolas","Microsoft YaHei",monospace; color:#1f2430;
    outline:none; margin-top:8px; }
  .col textarea:focus { border-color:#7aa7ff; background:#fff;
    box-shadow:0 0 0 3px rgba(90,140,255,.12); }
  .opts { display:flex; gap:8px; align-items:center; margin-top:10px; flex-wrap:wrap; }
  .opts label { font-size:12.5px; color:#6b7488; }

  button { border:1px solid #dfe3ea; background:#fff; color:#2b3242; cursor:pointer;
    padding:9px 16px; border-radius:10px; font-size:13.5px; transition:.15s;
    font-family:inherit; }
  button:hover { border-color:#bfc8da; background:#fafbff; }
  button.primary { background:#3d6cf0; border-color:#3d6cf0; color:#fff; font-weight:600;
    padding:10px 22px; }
  button.primary:hover { background:#2f5cdb; }
  button.primary.alt { background:#2eae6b; border-color:#2eae6b; }
  button.primary.alt:hover { background:#249159; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  select { padding:8px 10px; border-radius:10px; border:1px solid #dfe3ea;
    background:#fff; font-family:inherit; font-size:13.5px; color:#2b3242; }
  .col button.go { width:100%; margin-top:12px; }

  .shared { display:flex; gap:10px; align-items:center; margin:16px 0 4px; flex-wrap:wrap; }
  .dir { color:#5b6478; font-size:13px; margin:6px 0 12px;
    white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .dir b { color:#1f2430; font-weight:600; }
  .prog { display:none; height:6px; background:#e6e9f0; border-radius:3px;
    margin:0 0 10px; overflow:hidden; }
  .prog.on { display:block; }
  .prog > i { display:block; height:100%; width:0; background:#3d6cf0; transition:width .3s; }
  pre#log { background:#11151f; color:#c7d0e0; border-radius:12px; padding:14px 16px;
    height:280px; overflow:auto; font:12px/1.65 "Consolas",monospace;
    margin:0; white-space:pre-wrap; word-break:break-all; }
  .foot { display:flex; justify-content:space-between; margin-top:12px;
    font-size:12.5px; color:#8a93a6; }
  .foot a { color:#8a93a6; }
  .dot { display:inline-block; width:8px; height:8px; border-radius:50%;
    background:#c3cad8; margin-right:6px; vertical-align:1px; }
  .dot.run { background:#f0a600; } .dot.done { background:#2eae6b; }
  .dot.err { background:#e04f4f; }
  .banner { display:none; background:#fff7e6; border:1px solid #ffd591;
    border-radius:10px; padding:10px 14px; margin:0 0 14px; font-size:13px; color:#8a5a00; }
  .banner.err { background:#fff1f0; border-color:#ffa39e; color:#a8071a; }
  .bar { height:6px; background:#ffe7ba; border-radius:3px; margin-top:8px; overflow:hidden; }
  .bar > i { display:block; height:100%; width:0; background:#fa8c16; transition:width .3s; }
  .tag { font-size:12px; padding:2px 8px; border-radius:999px; background:#eef2ff; color:#3d6cf0; }
</style>
</head>
<body>
<div class="wrap">
  <div class="head">
    <div class="lang">
      <button class="lang-btn on" id="langZh">中文</button>
      <button class="lang-btn" id="langEn">EN</button>
    </div>
    <h1><span id="title" data-i18n="title">音视频下载器</span> <span class="tag" id="ver"></span></h1>
  </div>
  <p class="sub" id="sub" data-i18n="sub">左边下视频（默认带原声），右边下音频；每行一个链接。B站 / YouTube 专门适配过，Medal 等大多数网页视频站也能下，但没专门兼容，个别站可能只出音轨或只出画面。</p>

  <div class="banner" id="banner">
    <span id="bannerText"></span>
    <div class="bar"><i id="bar"></i></div>
  </div>

  <div class="cols">
    <div class="col">
      <h2><span data-i18n="vTitle">视频</span> <small data-i18n="vHint">默认带原声带</small></h2>
      <textarea id="vurls" placeholder="https://www.bilibili.com/video/BV1xxxxxxxxx
https://www.youtube.com/watch?v=xxxxxxxxxxx"></textarea>
      <div class="opts">
        <label for="quality" data-i18n="quality">画质</label>
        <select id="quality">
          <option value="best" data-i18n="qBest">最佳</option>
          <option value="1080">1080p</option>
          <option value="720">720p</option>
          <option value="480">480p</option>
          <option value="360">360p</option>
        </select>
        <label for="container" data-i18n="container">容器</label>
        <select id="container">
          <option value="mp4">mp4</option>
          <option value="mkv">mkv</option>
        </select>
      </div>
      <button id="goVideo" class="primary go" data-i18n="goVideo">下载视频</button>
    </div>

    <div class="col">
      <h2><span data-i18n="aTitle">音频</span> <small data-i18n="aHint">只留声音</small></h2>
      <textarea id="aurls" placeholder="https://www.bilibili.com/video/BV1xxxxxxxxx
https://www.youtube.com/watch?v=xxxxxxxxxxx"></textarea>
      <div class="opts">
        <label for="fmt" data-i18n="aFmt">格式</label>
        <select id="fmt">
          <option value="wav">wav</option>
          <option value="mp3">mp3</option>
        </select>
      </div>
      <button id="goAudio" class="primary alt go" data-i18n="goAudio">下载音频</button>
    </div>
  </div>

  <div class="shared">
    <button id="pick" data-i18n="pick">改保存路径</button>
    <button id="cancel" data-i18n="cancel" type="button">取消任务 / Cancel</button>
    <button id="retry" data-i18n="retry" type="button">重试未完成 / Retry</button>
    <button id="openFolder" data-i18n="openFolder" type="button">打开目录 / Open folder</button>
    <button id="updateEngine" data-i18n="updateEngine" type="button">更新下载引擎</button>
    <button id="clean" data-i18n="clean" type="button">清理登录缓存 / Clear cache</button>
    <button id="repair" data-i18n="repair" type="button">修复引擎 / Repair</button>
    <button id="login" data-i18n="login">登录 B站</button>
  </div>

  <div class="dir"><span data-i18n="savedTo">保存到：</span><b id="outdir">-</b></div>
  <div class="dir" id="engine" style="opacity:.75"></div>
  <div class="dir" id="loginMsg" style="margin:-8px 0 12px;color:#8a93a6"></div>
  <div class="prog" id="prog"><i id="progbar"></i></div>
  <pre id="results" style="white-space:pre-wrap;color:#566"></pre>
  <pre id="log">等待任务…</pre>

  <div class="foot">
    <span><span class="dot" id="dot"></span><span id="status">就绪</span></span>
    <a href="#" id="quit" data-i18n="quit">关闭服务</a>
  </div>
</div>

<script>
const $ = (s) => document.querySelector(s);
const LANG_KEY = 'audiodl.lang';
let ready = false;
let lang = localStorage.getItem(LANG_KEY)
  || ((navigator.language || 'zh').toLowerCase().startsWith('zh') ? 'zh' : 'en');

const ZH = {
  updateEngine: '更新下载引擎',
  repair: '修复引擎',
  clean: '清理登录缓存',
  openFolder: '打开目录',
  retry: '重试未完成',
  cancel: '取消任务',
  title: '音视频下载器',
  sub: '左边下视频（默认带原声），右边下音频；每行一个链接。B站 / YouTube 专门适配过，Medal 等大多数网页视频站也能下，但没专门兼容，个别站可能只出音轨或只出画面。',
  vTitle: '视频',
  vHint: '默认带原声带',
  aTitle: '音频',
  aHint: '只留声音',
  quality: '画质',
  qBest: '最佳',
  container: '容器',
  aFmt: '格式',
  goVideo: '下载视频',
  goAudio: '下载音频',
  pick: '改保存路径',
  login: '登录 B站',
  savedTo: '保存到：',
  engine: '引擎：',
  notReady: '未就绪',
  builtin: '内置',
  logIdle: '等待任务…',
  ready: '就绪',
  preparing: '准备下载引擎…',
  batchDone: (o, f) => '上一批结束：成功 ' + o + '，失败 ' + f,
  runningLine: (cur, o, f, pct, stage) => {
    let s = '下载中 ' + cur + '  成功 ' + o + ' / 失败 ' + f;
    if (typeof pct === 'number' && pct >= 0) s += '  ' + pct.toFixed(1) + '%';
    if (stage) s += '  ' + stage;
    return s;
  },
  quit: '关闭服务',
  confirmQuit: '关闭本地服务？关掉后网页就不能用了。',
  closed: '服务已关闭，可以直接关掉这个标签页了。',
  needUrl: '先粘贴至少一个 http(s) 链接',
  startFail: '启动失败',
  picking: '选择中…',
  pickFail: '选择失败',
  opFail: '操作失败',
  saving: '保存中…',
  saveLogin: '保存登录信息',
  loggedIn: (n) => '已登录 B站（' + n + ' 条）',
  relogin: '重新登录 B站'
};

const EN = {
  updateEngine: 'Update yt-dlp',
  repair: 'Repair engines',
  clean: 'Clear login cache',
  openFolder: 'Open folder',
  retry: 'Retry unfinished',
  cancel: 'Cancel task',
  title: 'Audio & Video Downloader',
  sub: 'Video on the left (original audio kept), audio on the right — one link per line. Bilibili and YouTube are tuned; most other web video sites such as Medal also work, though not specifically supported — some may yield audio only or video only.',
  vTitle: 'Video',
  vHint: 'keeps the original audio',
  aTitle: 'Audio',
  aHint: 'sound only',
  quality: 'Quality',
  qBest: 'Best',
  container: 'Container',
  aFmt: 'Format',
  goVideo: 'Download video',
  goAudio: 'Download audio',
  pick: 'Change folder',
  login: 'Log in to Bilibili',
  savedTo: 'Saving to: ',
  engine: 'Engine: ',
  notReady: 'not ready',
  builtin: 'built-in',
  logIdle: 'Waiting for a job…',
  ready: 'Ready',
  preparing: 'Preparing engines…',
  batchDone: (o, f) => 'Last batch finished: ' + o + ' ok, ' + f + ' failed',
  runningLine: (cur, o, f, pct, stage) => {
    let s = 'Downloading ' + cur + '  ·  ' + o + ' ok / ' + f + ' failed';
    if (typeof pct === 'number' && pct >= 0) s += '  ' + pct.toFixed(1) + '%';
    if (stage) s += '  ' + stage;
    return s;
  },
  quit: 'Shut down',
  confirmQuit: 'Shut down the local server? The page will stop working.',
  closed: 'Server stopped — you can close this tab now.',
  needUrl: 'Paste at least one http(s) link first.',
  startFail: 'Failed to start',
  picking: 'Choosing…',
  pickFail: 'Folder pick failed',
  opFail: 'Action failed',
  saving: 'Saving…',
  saveLogin: 'Save login',
  loggedIn: (n) => 'Logged in (' + n + ' cookies)',
  relogin: 'Switch account'
};

const SRC_EN = { '内置': 'built-in', '注册表': 'registry', 'PATH': 'PATH',
                 '常见目录': 'common dir', '旧目录': 'legacy dir' };

function T() { return lang === 'en' ? EN : ZH; }

function applyLang(next) {
  if (next) lang = next;
  const t = T();
  document.documentElement.lang = lang === 'en' ? 'en' : 'zh-CN';
  document.title = 'MediaDL';
  $('#title').textContent = t.title;
  $('#sub').textContent = t.sub;
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    const k = el.getAttribute('data-i18n');
    if (typeof t[k] === 'string') el.textContent = t[k];
  });
  $('#langZh').classList.toggle('on', lang === 'zh');
  $('#langEn').classList.toggle('on', lang === 'en');
  localStorage.setItem(LANG_KEY, lang);
  if (typeof tick === 'function') tick();
}

function srcName(src) {
  if (!src) return T().builtin;
  return lang === 'en' ? (SRC_EN[src] || src) : src;
}

function renderLogs(lines) {
  const box = $('#log');
  const atBottom = box.scrollTop + box.clientHeight >= box.scrollHeight - 30;
  box.textContent = lines.length ? lines.join('\n') : T().logIdle;
  if (atBottom) box.scrollTop = box.scrollHeight;
}

let initialized = false, picking = false, lastState = {}, pollBusy = false;
async function tick() {
  if (pollBusy) return;
  pollBusy = true;
  const t = T();
  try {
    const r = await fetch('/api/state', { cache: 'no-store' });
    const d = await r.json();
    lastState = d;
    $('#outdir').textContent = d.outdir;
    const eng = d.engine || {};
    const src = eng.source || {};
    const parts = [];
    if (eng.ytdlp) parts.push('yt-dlp (' + srcName(src.ytdlp) + ')');
    if (eng.ffmpeg) parts.push('ffmpeg (' + srcName(src.ffmpeg) + ')');
    $('#engine').textContent = t.engine + (parts.length ? parts.join('  +  ') : t.notReady);
    $('#ver').textContent = 'v' + (d.version || '');

    if (!initialized) $('#fmt').value = d.fmt || 'wav';
    if (!initialized) $('#quality').value = d.quality || 'best';
    if (!initialized) $('#container').value = d.container || 'mp4';

    initialized = true;
    const prep = d.prep || {};
    const banner = $('#banner');
    if (prep.needed && !prep.done) {
      banner.style.display = 'block';
      banner.className = 'banner' + (prep.error ? ' err' : '');
      $('#bannerText').textContent = prep.error
        || (lang === 'en' ? t.preparing + ' ' + (prep.pct || 0) + '%' : (prep.stage || t.preparing));
      $('#bar').style.width = (prep.pct || 0) + '%';
      ready = false;
    } else if (prep.error) {
      banner.style.display = 'block';
      banner.className = 'banner err';
      $('#bannerText').textContent = prep.error;
      ready = false;
    } else {
      banner.style.display = 'none';
      ready = true;
    }

    const running = d.status === 'running';
    const pct = typeof d.progress === 'number' ? d.progress : -1;

    const dot = $('#dot');
    dot.className = 'dot';
    let text = t.ready;
    if (!ready) {
      text = t.preparing;
    } else if (running) {
      dot.classList.add('run');
      text = t.runningLine(d.current || '', d.ok, d.fail, pct, d.stage || '');
    } else if (d.status === 'done') {
      dot.classList.add(d.fail ? 'err' : 'done');
      text = t.batchDone(d.ok, d.fail);
    }
    $('#status').textContent = text;

    const prog = $('#prog');
    if (running && pct >= 0) {
      prog.classList.add('on');
      $('#progbar').style.width = pct.toFixed(1) + '%';
    } else if (!running) {
      prog.classList.remove('on');
    }

    $('#goVideo').disabled = running || !ready;
    $('#goAudio').disabled = running || !ready;
    $('#pick').disabled = running || picking;
    $('#cancel').disabled = !running;
    $('#retry').disabled = running || !(d.failed_urls || []).length;
    $('#repair').disabled = running || (!ready && !prep.error);

    const lg = d.login || {};
    const btn = $('#login');
    if (lg.busy) {
      btn.textContent = t.saving;
      btn.disabled = true;
    } else if (lg.open) {
      btn.textContent = t.saveLogin;
      btn.disabled = false;
    } else if (lg.saved) {
      btn.textContent = t.loggedIn(lg.count);
      btn.disabled = false;
    } else {
      btn.textContent = d.cookies ? t.relogin : t.login;
      btn.disabled = false;
    }
    $('#loginMsg').textContent = lg.error || lg.hint || '';

    $('#results').textContent = (d.results || []).map(x => x.path).join('\n');
    renderLogs(d.logs || []);
  } catch (e) {
    $('#status').textContent = lang === 'en' ? 'Connection lost. Reopen MediaDL to reconnect.' : '连接中断，请重新启动 MediaDL；未完成任务可重试。';
    $('#goVideo').disabled = $('#goAudio').disabled = true;
  } finally { pollBusy = false; }
}

function collect(id) {
  return $(id).value.split(/[\s,;]+/).filter(u => /^https?:\/\//i.test(u));
}

async function startJob(mode) {
  const urls = collect(mode === 'video' ? '#vurls' : '#aurls');
  if (!urls.length) { alert(T().needUrl); return; }
  const body = { urls, mode, fmt: $('#fmt').value, quality: $('#quality').value, container: $('#container').value };
  if (mode === 'video') {
    body.quality = $('#quality').value;
    body.container = $('#container').value;
  } else {
    body.fmt = $('#fmt').value;
  }
  const btn = mode === 'video' ? $('#goVideo') : $('#goAudio');
  btn.disabled = true;
  try {
    const r = await fetch('/api/start', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body)
    });
    const d = await r.json();
    if (!d.ok) alert(d.error || T().startFail);
  } catch (e) {
    alert(T().startFail);
  }
  tick();
}

$('#langZh').onclick = () => applyLang('zh');
$('#langEn').onclick = () => applyLang('en');
$('#goVideo').onclick = () => startJob('video');
$('#goAudio').onclick = () => startJob('audio');

$('#pick').onclick = async () => {
  picking = true;
  $('#pick').disabled = true;
  $('#pick').textContent = T().picking;
  try {
    const r = await fetch('/api/pick', { method: 'POST' });
    const d = await r.json();
    if (!d.ok && !d.cancelled) alert(d.error || T().pickFail);
  } catch (e) { alert(T().pickFail); }
  picking = false;
  $('#pick').textContent = T().pick;
  $('#pick').disabled = false;
  tick();
};

async function action(path) {
  try {
    const r = await fetch(path, {method:'POST'}); const d = await r.json();
    if (!r.ok || d.error) alert(d.error || 'Operation failed');
  } catch(e) { alert('连接失败 / Connection failed'); }
  tick();
}
$('#cancel').onclick = () => action('/api/cancel');
$('#openFolder').onclick = () => action('/api/open');
$('#repair').onclick = () => action('/api/repair');
$('#updateEngine').onclick = () => action('/api/update');
$('#clean').onclick = () => action('/api/clean');
$('#retry').onclick = async () => {
  const mode = lastState.mode || 'audio';
  $(mode === 'video' ? '#vurls' : '#aurls').value = (lastState.failed_urls || []).join('\n');
  await startJob(mode);
};
$('#login').onclick = async () => {
  let open = false;
  try {
    const st = await (await fetch('/api/state', { cache: 'no-store' })).json();
    open = !!((st.login || {}).open);
  } catch (e) {}
  const url = open ? '/api/login/save' : '/api/login/start';
  $('#login').disabled = true;
  try {
    const d = await (await fetch(url, { method: 'POST' })).json();
    if (!d.ok) alert(d.error || T().opFail);
  } catch (e) { alert(T().opFail); }
  $('#login').disabled = false;
  tick();
};

$('#quit').onclick = async (e) => {
  e.preventDefault();
  if (!confirm(lang === 'en' ? 'Cancel active work and shut down?' : '取消进行中的任务并关闭服务？')) return;
  try { await fetch('/api/quit', { method: 'POST' }); } catch (e) {}
  document.body.innerHTML = '<div style="padding:60px;text-align:center;color:#7a8296;font-size:15px">' +
    T().closed + '</div>';
};

document.addEventListener('keydown', (e) => {
  if (!(e.ctrlKey || e.metaKey) || e.key !== 'Enter') return;
  if (document.activeElement === $('#aurls')) {
    if (!$('#goAudio').disabled) $('#goAudio').click();
  } else if (!$('#goVideo').disabled) {
    $('#goVideo').click();
  }
});

applyLang(lang);
setInterval(tick, 1500); tick();
window.addEventListener('beforeunload', function () {
  try { navigator.sendBeacon('/api/bye', '{}'); } catch (e) {}
});
</script>
</body>
</html>
"""


# ---------------------------------------------------------------- main
def find_port(start):
    for port in range(start, start + 20):
        sock = None
        try:
            sock = socket.socket()
            sock.bind(("127.0.0.1", port))
            return port
        except OSError:
            continue
        finally:
            if sock:
                sock.close()
    return start


def already_running():
    global PORT
    for port in range(PORT, PORT + 20):
        try:
            with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % port, timeout=0.15) as resp:
                if json.load(resp).get("app") == APP_NAME:
                    PORT = port
                    return True
        except Exception: pass
    return False

def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(BIN_DIR, exist_ok=True)

    if not acquire_instance():
        return
    restore_job()
    if already_running():
        webbrowser.open("http://127.0.0.1:%d/" % PORT)
        return

    _REPAIR_LOCK.acquire()
    threading.Thread(target=repair_engines, daemon=True).start()

    port = find_port(PORT)
    url = "http://127.0.0.1:%d/" % port
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=_watchdog, daemon=True).start()
    srv.daemon_threads = True
    print("%s %s serving on %s" % (APP_NAME, APP_VERSION, url))
    if os.environ.get("AUDIODL_NO_BROWSER") != "1":
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()


if __name__ == "__main__":
    if sys.stdout is None or sys.stderr is None:
        try:
            os.makedirs(os.path.dirname(LOG_PATH) or ".", exist_ok=True)
            logfh = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
            sys.stdout = logfh
            sys.stderr = logfh
        except Exception:
            pass
    main()
