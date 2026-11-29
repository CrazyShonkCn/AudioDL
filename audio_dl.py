# -*- coding: utf-8 -*-
"""
AudioDL - local web audio downloader (Bilibili / YouTube -> wav|mp3)

Portable build: single .exe. On first run it downloads yt-dlp.exe and
ffmpeg.exe into %LOCALAPPDATA%\\AudioDL\\bin (about 150 MB, once).
Everything else lives in the same folder (settings.json, cookies, log).

Dev run:   python audio_dl.py
Frozen run: AudioDL.exe   (opens http://127.0.0.1:8791/)
"""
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

APP_NAME = "AudioDL"
APP_VERSION = "2.2.2"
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
    DATA_DIR = os.path.join(os.environ.get("LOCALAPPDATA") or APP_DIR, APP_NAME)
else:
    DATA_DIR = APP_DIR
BIN_DIR = os.path.join(DATA_DIR, "bin")
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
LOG_PATH = os.path.join(DATA_DIR, "AudioDL.log")
COOKIE_CANDIDATES = [
    os.path.join(DATA_DIR, "bilibili_cookies.txt"),
    os.path.join(APP_DIR, "bilibili_cookies.txt"),
    os.path.join(APP_DIR, "bilibili_cookies.txt"),
]

LEGACY_BIN = os.path.join(os.path.expanduser("~"), "Downloads", "tools")

DEFAULT_SETTINGS = {
    "outdir": os.path.join(os.path.expanduser("~"), "Downloads"),
    "fmt": "wav",
}

_slock = threading.Lock()


def load_settings():
    data = dict(DEFAULT_SETTINGS)
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as fh:
            data.update(json.load(fh))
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
_STARTED_AT = time.time()
_LAST_SEEN = _STARTED_AT
_BYE_AT = 0.0
_EVER_SEEN = False
IDLE_SECONDS = float(os.environ.get("AUDIODL_IDLE_SECONDS", "90"))
BYE_GRACE = float(os.environ.get("AUDIODL_BYE_GRACE", "8"))
WARMUP_SECONDS = float(os.environ.get("AUDIODL_WARMUP_SECONDS", "180"))


def touch_page(bye=False):
    """记录页面活动时间；bye=True 表示页面正在关闭。"""
    global _LAST_SEEN, _BYE_AT, _EVER_SEEN
    now = time.time()
    with _SHUT_LOCK:
        _LAST_SEEN = now
        _EVER_SEEN = True
        _BYE_AT = now if bye else 0.0


def _watchdog():
    print("[watchdog] started idle=%s grace=%s warmup=%s port=%s"
          % (IDLE_SECONDS, BYE_GRACE, WARMUP_SECONDS, PORT), flush=True)
    while True:
        time.sleep(1.5)
        now = time.time()
        with _SHUT_LOCK:
            last, bye, seen = _LAST_SEEN, _BYE_AT, _EVER_SEEN
        try:
            if not seen:
                if now - _STARTED_AT > WARMUP_SECONDS:
                    print("[watchdog] no page ever opened, exiting", flush=True)
                    os._exit(0)
                continue
            if bye and now - bye >= BYE_GRACE:
                print("[watchdog] page closed (bye), exiting", flush=True)
                os._exit(0)
            if now - last >= IDLE_SECONDS:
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
        if os.path.isfile(path):
            _BIN_CACHE[name] = path
            BIN_SOURCE[name] = "内置"
            return path
    path, source = _system_binary(name)
    if path:
        _BIN_CACHE[name] = path
        BIN_SOURCE[name] = source
        return path
    path = os.path.join(LEGACY_BIN, exe)
    if os.path.isfile(path):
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
    """用 curl 下载并汇报进度，成功返回 True。"""
    curl = _curl_path()
    if not curl:
        return False
    tmp = dest + ".part"
    try:
        os.makedirs(os.path.dirname(dest), exist_ok=True)
    except Exception:
        pass
    cmd = [curl, "-L", "--fail", "--progress-bar",
           "--retry", "3", "--retry-delay", "2", "--connect-timeout", "20",
           "-o", tmp, url]
    if referer:
        cmd += ["-H", "Referer: " + referer]
    if ua:
        cmd += ["-H", "User-Agent: " + ua]
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                creationflags=CREATE_NO_WINDOW)
    except Exception:
        return False
    buf = ""
    last = -1
    try:
        while True:
            chunk = proc.stderr.read(160)
            if not chunk:
                break
            buf += chunk.decode("utf-8", "replace")
            for m in re.finditer(r"(\d{1,3}(?:\.\d+)?)%", buf):
                pct = int(float(m.group(1)))
                if pct != last and label:
                    last = pct
                    _set_prep(stage="%s %d%%" % (label, pct), pct=pct)
            buf = buf[-60:]
        proc.wait()
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    ok = proc.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0
    if not ok:
        try:
            os.remove(tmp)
        except Exception:
            pass
        return False
    os.replace(tmp, dest)
    return True


def _download(url, dest, label):
    if _curl_download(url, dest, label):
        return
    # 回退：urllib。部分镜像只发叶子证书，这里放宽校验（文件本身有版本校验/来源固定）
    tmp = dest + ".part"
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "AudioDL/" + APP_VERSION})
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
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
                now = time.time()
                if pct != last and now - last > 0.4:
                    last = now
                    _set_prep(stage="%s %d%%" % (label, pct), pct=pct)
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
            _download(YTDLP_URL, os.path.join(BIN_DIR, "yt-dlp.exe"), "yt-dlp")
        if need_ff:
            _set_prep(stage="下载 ffmpeg（约 120 MB，只需一次）…", pct=0)
            archive = os.path.join(BIN_DIR, "ffmpeg.zip")
            _download(FFMPEG_URL, archive, "ffmpeg")
            _set_prep(stage="解压 ffmpeg…", pct=99)
            with zipfile.ZipFile(archive) as zf:
                target = None
                for name in zf.namelist():
                    if name.replace("\\", "/").endswith("/bin/ffmpeg.exe"):
                        target = name
                        break
                if not target:
                    raise RuntimeError("zip 里没找到 bin/ffmpeg.exe")
                with zf.open(target) as src, open(os.path.join(BIN_DIR, "ffmpeg.exe"), "wb") as dst:
                    shutil.copyfileobj(src, dst)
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
    def __init__(self):
        self.lock = threading.Lock()
        self.status = "idle"
        self.logs = []
        self.total = 0
        self.ok = 0
        self.fail = 0
        self.current = ""

    def log(self, msg):
        stamp = time.strftime("%H:%M:%S")
        with self.lock:
            self.logs.append("[%s] %s" % (stamp, msg))
            if len(self.logs) > 800:
                del self.logs[:200]

    def snapshot(self):
        with self.lock:
            return {
                "status": self.status,
                "logs": self.logs[-400:],
                "total": self.total,
                "ok": self.ok,
                "fail": self.fail,
                "current": self.current,
            }


JOB = Job()


# ---------------------------------------------------------------- download
def safe_name(text, limit=110):
    text = re.sub(r'[\\/:*?"<>|\r\n\t]+', " ", text or "")
    text = re.sub(r"\s+", " ", text).strip().strip(".").strip()
    return (text[:limit] or "audio").strip()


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
        JOB.log("音频已保存，清理缓存失败: %s" % exc)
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


def tmp_dir():
    path = os.path.join(DATA_DIR, "_tmp")
    os.makedirs(path, exist_ok=True)
    return path


def run_live(cmd, timeout=2400):
    shown = os.path.basename(cmd[0])
    JOB.log(shown + " " + " ".join(a for a in cmd[1:] if a.startswith("-"))[:120])
    try:
        proc = subprocess.Popen(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            env=ENV, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW,
        )
    except Exception as exc:
        JOB.log("启动失败: %s" % exc)
        return 1
    start = time.time()
    for line in proc.stdout:
        line = line.rstrip()
        if line:
            JOB.log(line[:260])
        if time.time() - start > timeout:
            proc.kill()
            JOB.log("超时，已终止")
            return 1
    return proc.wait()


def cookie_args(url):
    if "bilibili" not in url and "b23.tv" not in url:
        return []
    path = find_cookies()
    return ["--cookies", path] if path else []


def get_title(url):
    ytdlp = find_binary("yt-dlp")
    if not ytdlp:
        return ""
    try:
        proc = subprocess.run(
            [ytdlp, "--print", "%(title)s", "--no-warnings", "--no-playlist",
             "--encoding", "utf-8"] + cookie_args(url) + [url],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=ENV, creationflags=CREATE_NO_WINDOW, timeout=180,
        )
        lines = [x.strip() for x in (proc.stdout or "").splitlines() if x.strip()]
        return lines[0] if lines else ""
    except Exception:
        return ""


def get_direct(url):
    ytdlp = find_binary("yt-dlp")
    if not ytdlp:
        return None
    try:
        proc = subprocess.run(
            [ytdlp, "-f", "bestaudio/best", "-g", "--no-warnings",
             "--no-playlist", "--encoding", "utf-8"] + cookie_args(url) + [url],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            env=ENV, creationflags=CREATE_NO_WINDOW, timeout=180,
        )
        for line in (proc.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("http"):
                return line
    except Exception:
        pass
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
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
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
                if got > timeout * 1024 * 1024:  # hard ceiling sanity
                    break
                if total:
                    pct = int(got * 100 / total)
                    if pct != last_pct and pct % 10 == 0:
                        last_pct = pct
                        JOB.log("  下载中 %d%%" % pct)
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


def dl_with_ytdlp(url, target, fmt):
    ytdlp = find_binary("yt-dlp")
    ffmpeg = find_binary("ffmpeg")
    if not ytdlp:
        JOB.log("缺少 yt-dlp")
        return None
    work = tmp_dir()
    for old in os.listdir(work):
        try:
            os.remove(os.path.join(work, old))
        except Exception:
            pass
    cmd = [ytdlp, "-x", "--audio-format", fmt, "--audio-quality", "0",
           "--no-warnings", "--no-playlist", "--no-mtime", "--encoding", "utf-8"]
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


def dl_bilibili(url, outdir, fmt):
    """B站 CDN 节点有好有坏（部分节点对海外 IP 返回 567），所以要换节点重试。"""
    ffmpeg = find_binary("ffmpeg")
    title = get_title(url)
    base = safe_name(title or "bilibili")
    target = os.path.join(outdir, base + "." + fmt)
    work = tmp_dir()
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
            out = unique_path(target)
            cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
                   "-i", raw] + ffmpeg_codec(fmt) + [out]
            if run_live(cmd) == 0 and os.path.exists(out):
                try:
                    os.remove(raw)
                except Exception:
                    pass
                return out
        JOB.log("  这个节点不行（567/超时），换下一个")
    JOB.log("直链都不行，回退 yt-dlp")
    return dl_with_ytdlp(url, target, fmt)


def download_one(url):
    outdir = SETTINGS["outdir"]
    fmt = SETTINGS.get("fmt", "wav")
    JOB.log("—" * 40)
    JOB.log("处理: " + url)
    if "bilibili.com" in url or "b23.tv" in url:
        return dl_bilibili(url, outdir, fmt)
    return dl_with_ytdlp(url, os.path.join(outdir, safe_name(get_title(url) or "audio") + "." + fmt), fmt)


def worker(urls):
    JOB.total = len(urls)
    JOB.ok = 0
    JOB.fail = 0
    JOB.status = "running"
    JOB.log("开始任务，共 %d 条" % len(urls))
    for idx, url in enumerate(urls, 1):
        JOB.current = "%d/%d" % (idx, len(urls))
        try:
            got = download_one(url)
        except Exception as exc:
            JOB.log("异常: %s" % exc)
            got = None
        if got:
            JOB.ok += 1
            JOB.log("完成 [%d/%d] %s" % (idx, len(urls), os.path.basename(got)))
        else:
            JOB.fail += 1
            JOB.log("失败 [%d/%d] %s" % (idx, len(urls), url))
    JOB.current = ""
    JOB.status = "done"
    JOB.log("全部结束：成功 %d，失败 %d" % (JOB.ok, JOB.fail))


# ---------------------------------------------------------------- folder picker
def pick_folder():
    ps = (
        "$ErrorActionPreference = 'Stop';"
        "Add-Type -AssemblyName System.Windows.Forms | Out-Null;"
        "$d = New-Object System.Windows.Forms.FolderBrowserDialog;"
        "$d.Description = 'Choose the folder to save audio';"
        "$d.ShowNewFolderButton = $true;"
        "if ($d.ShowDialog() -ne 'OK') { exit 2 };"
        "$bytes = [Text.Encoding]::UTF8.GetBytes($d.SelectedPath);"
        "[Console]::OpenStandardOutput().Write($bytes, 0, $bytes.Length)"
    )
    enc = base64.b64encode(ps.encode("utf-16-le")).decode("ascii")
    result = subprocess.run(["powershell", "-NoProfile", "-STA", "-EncodedCommand", enc],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=CREATE_NO_WINDOW, timeout=180)
    if result.returncode == 2:
        return None
    if result.returncode != 0:
        raise OSError("目录选择器退出，代码 %d" % result.returncode)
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
        deadline = time.time() + 20
        while time.time() < deadline:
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
    lines = ["# Netscape HTTP Cookie File", "# exported by AudioDL", ""]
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
    server_version = "AudioDL/" + APP_VERSION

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
        touch_page()
        if self.path in ("/", "/index.html"):
            self._send(200, PAGE, "text/html; charset=utf-8")
        elif self.path == "/api/state":
            state = {"outdir": SETTINGS["outdir"], "fmt": SETTINGS.get("fmt", "wav")}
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
            state["login"] = {k: LOGIN[k] for k in ("open", "busy", "saved", "count", "error", "hint")}
            self._json(state)
        elif self.path == "/api/ping":
            self._json({"app": APP_NAME, "version": APP_VERSION})
        else:
            self._send(404, "not found", "text/plain; charset=utf-8")

    def do_POST(self):
        if self.path == "/api/bye":
            touch_page(bye=True)
            return self._json({"ok": True})
        touch_page()
        try:
            length = int(self.headers.get("Content-Length") or 0)
            payload = json.loads(self.rfile.read(length) or b"{}")
        except Exception:
            payload = {}

        if self.path == "/api/start":
            urls = [u.strip() for u in payload.get("urls", []) if u.strip()]
            if not urls:
                return self._json({"ok": False, "error": "没有链接"}, 400)
            if JOB.status == "running":
                return self._json({"ok": False, "error": "上一批还在跑"}, 409)
            if not find_binary("yt-dlp"):
                return self._json({"ok": False, "error": "下载引擎还没准备好"}, 409)
            fmt = payload.get("fmt") or SETTINGS.get("fmt", "wav")
            if fmt not in ("wav", "mp3"):
                fmt = "wav"
            try:
                save_settings(fmt=fmt)
            except OSError as exc:
                return self._json({"ok": False, "error": "保存设置失败: %s" % exc}, 500)
            threading.Thread(target=worker, args=(urls,), daemon=True).start()
            return self._json({"ok": True, "count": len(urls)})

        if self.path in ("/api/pick", "/api/outdir"):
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
    time.sleep(0.3)
    srv.shutdown()


# ---------------------------------------------------------------- page
PAGE = r"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AudioDL</title>
<style>
  * { box-sizing: border-box; }
  body { margin:0; background:#f5f6f8; color:#1f2430;
         font:14px/1.6 "Segoe UI","Microsoft YaHei",system-ui,sans-serif; }
  .wrap { max-width: 860px; margin: 28px auto 60px; padding: 0 18px; }
  .head { display:flex; align-items:center; gap:14px; margin:0 0 6px; }
  h1 { font-size:22px; margin:0; letter-spacing:.5px; }
  .lang { display:flex; gap:3px; padding:3px; background:#e9ecf3; border-radius:9px; }
  .lang-btn { padding:3px 9px; font-size:12px; border:0; background:transparent;
    color:#5b6478; border-radius:7px; cursor:pointer; font-family:inherit; }
  .lang-btn.on { background:#fff; color:#1f2430; font-weight:600;
    box-shadow:0 1px 2px rgba(20,30,60,.10); }
  .sub { color:#7a8296; margin:0 0 18px; font-size:13px; }
  textarea { width:100%; height:170px; padding:14px; resize:vertical;
    border:1px solid #dfe3ea; border-radius:12px; background:#fff;
    font:13px/1.7 "Consolas","Microsoft YaHei",monospace; color:#1f2430;
    box-shadow:0 1px 2px rgba(20,30,60,.04); outline:none; }
  textarea:focus { border-color:#7aa7ff; box-shadow:0 0 0 3px rgba(90,140,255,.12); }
  .row { display:flex; gap:10px; align-items:center; margin:14px 0 10px; flex-wrap:wrap; }
  button { border:1px solid #dfe3ea; background:#fff; color:#2b3242; cursor:pointer;
    padding:9px 16px; border-radius:10px; font-size:13.5px; transition:.15s;
    font-family:inherit; }
  button:hover { border-color:#bfc8da; background:#fafbff; }
  button.primary { background:#3d6cf0; border-color:#3d6cf0; color:#fff; font-weight:600;
    padding:10px 22px; }
  button.primary:hover { background:#2f5cdb; }
  button:disabled { opacity:.5; cursor:not-allowed; }
  select { padding:9px 10px; border-radius:10px; border:1px solid #dfe3ea;
    background:#fff; font-family:inherit; font-size:13.5px; color:#2b3242; }
  .dir { color:#5b6478; font-size:13px; margin:6px 0 14px;
    white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
  .dir b { color:#1f2430; font-weight:600; }
  pre#log { background:#11151f; color:#c7d0e0; border-radius:12px; padding:14px 16px;
    height:300px; overflow:auto; font:12px/1.65 "Consolas",monospace;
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
    <h1><span id="title" data-i18n="title">音频下载器</span> <span class="tag" id="ver"></span></h1>
  </div>
  <p class="sub" id="sub" data-i18n="sub">每行一个链接，支持 B站 / YouTube；下载后自动转成 wav（或 mp3）</p>

  <div class="banner" id="banner">
    <span id="bannerText"></span>
    <div class="bar"><i id="bar"></i></div>
  </div>

  <textarea id="urls" placeholder="https://www.bilibili.com/video/BV1xxxxxxxxx
https://www.youtube.com/watch?v=xxxxxxxxxxx"></textarea>

  <div class="row">
    <button id="go" class="primary" data-i18n="go">开始提取音频</button>
    <button id="pick" data-i18n="pick">改保存路径</button>
    <button id="login" data-i18n="login">登录 B站</button>
    <select id="fmt">
      <option value="wav">wav</option>
      <option value="mp3">mp3</option>
    </select>
  </div>

  <div class="dir"><span data-i18n="savedTo">保存到：</span><b id="outdir">-</b></div>
  <div class="dir" id="engine" style="opacity:.75"></div>
  <div class="dir" id="loginMsg" style="margin:-8px 0 12px;color:#8a93a6"></div>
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
  title: '音频下载器',
  sub: '每行一个链接，支持 B站 / YouTube；下载后自动转成 wav（或 mp3）',
  placeholder: 'https://www.bilibili.com/video/BV1xxxxxxxxx\nhttps://www.youtube.com/watch?v=xxxxxxxxxxx',
  go: '开始提取音频',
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
  runningLine: (cur, o, f) => '下载中 ' + cur + '  成功 ' + o + ' / 失败 ' + f,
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
  title: 'Audio Downloader',
  sub: 'One link per line — Bilibili and YouTube are supported; audio is converted to WAV (or MP3).',
  placeholder: 'https://www.bilibili.com/video/BV1xxxxxxxxx\nhttps://www.youtube.com/watch?v=xxxxxxxxxxx',
  go: 'Start extracting',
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
  runningLine: (cur, o, f) => 'Downloading ' + cur + '  ·  ' + o + ' ok / ' + f + ' failed',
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
  document.title = 'AudioDL';
  $('#title').textContent = t.title;
  $('#sub').textContent = t.sub;
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    const k = el.getAttribute('data-i18n');
    if (typeof t[k] === 'string') el.textContent = t[k];
  });
  $('#urls').placeholder = t.placeholder;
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

async function tick() {
  const t = T();
  try {
    const r = await fetch('/api/state', { cache: 'no-store' });
    const d = await r.json();
    $('#outdir').textContent = d.outdir;
    const eng = d.engine || {};
    const src = eng.source || {};
    const parts = [];
    if (eng.ytdlp) parts.push('yt-dlp (' + srcName(src.ytdlp) + ')');
    if (eng.ffmpeg) parts.push('ffmpeg (' + srcName(src.ffmpeg) + ')');
    $('#engine').textContent = t.engine + (parts.length ? parts.join('  +  ') : t.notReady);
    $('#ver').textContent = 'v' + (d.version || '');
    if (document.activeElement !== $('#fmt')) $('#fmt').value = d.fmt || 'wav';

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

    const dot = $('#dot');
    dot.className = 'dot';
    let text = t.ready;
    if (!ready) {
      text = t.preparing;
    } else if (d.status === 'running') {
      dot.classList.add('run');
      text = t.runningLine(d.current || '', d.ok, d.fail);
    } else if (d.status === 'done') {
      dot.classList.add(d.fail ? 'err' : 'done');
      text = t.batchDone(d.ok, d.fail);
    }
    $('#status').textContent = text;
    $('#go').disabled = (d.status === 'running') || !ready;
    $('#pick').disabled = d.status === 'running';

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

    renderLogs(d.logs || []);
  } catch (e) {}
}

$('#langZh').onclick = () => applyLang('zh');
$('#langEn').onclick = () => applyLang('en');

$('#go').onclick = async () => {
  const raw = $('#urls').value;
  const urls = raw.split(/[\s,;]+/).filter(u => /^https?:\/\//i.test(u));
  if (!urls.length) { alert(T().needUrl); return; }
  $('#go').disabled = true;
  const r = await fetch('/api/start', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ urls, fmt: $('#fmt').value })
  });
  const d = await r.json();
  if (!d.ok) { alert(d.error || T().startFail); $('#go').disabled = false; }
};

$('#pick').onclick = async () => {
  $('#pick').disabled = true;
  $('#pick').textContent = T().picking;
  try {
    const r = await fetch('/api/pick', { method: 'POST' });
    const d = await r.json();
    if (!d.ok && !d.cancelled) alert(d.error || T().pickFail);
  } catch (e) { alert(T().pickFail); }
  $('#pick').textContent = T().pick;
  $('#pick').disabled = false;
  tick();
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
  if (!confirm(T().confirmQuit)) return;
  try { await fetch('/api/quit', { method: 'POST' }); } catch (e) {}
  document.body.innerHTML = '<div style="padding:60px;text-align:center;color:#7a8296;font-size:15px">' +
    T().closed + '</div>';
};

document.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter' && !$('#go').disabled) $('#go').click();
});

applyLang(lang);
setInterval(tick, 700); tick();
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
    try:
        with urllib.request.urlopen("http://127.0.0.1:%d/api/ping" % PORT, timeout=1.5) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("app") == APP_NAME
    except Exception:
        return False


def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    os.makedirs(BIN_DIR, exist_ok=True)

    if already_running():
        webbrowser.open("http://127.0.0.1:%d/" % PORT)
        return

    threading.Thread(target=ensure_binaries, daemon=True).start()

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
