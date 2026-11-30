# MediaDL

> 一个跑在自己电脑上的**音视频下载器**：粘贴链接，想要视频就留 MP4（默认带原声），
> 想要音频就转成 WAV 或 MP3。单文件 exe，免安装、免 Python、免配置。

**中文** | [English](README_en.md)

> **3.0 之前的三个版本（2.0 / 2.1 / 2.2）只支持音频下载。** 视频下载（MP4 / MKV）是 3.0 才加的，
> 从 2.x 直接升级上来即可，登录态和设置会保留。

> **不只是 B站 / YouTube。** 这套工具底层用的是 yt-dlp，所以绝大多数网页视频站都能下——
> 微博、Twitter/X、TikTok、Twitch、Vimeo、Medal、各种论坛和博客里嵌的视频，只要 yt-dlp 认得就能拿到。
> 但这些站**没有专门做过兼容**，所以个别网站可能只能下到音频、或者只能下到视频，
> 也可能因为要登录、有 DRM、用的是特殊播放器而失败。遇到这种就当"能用就行"，别指望每个站都完美。
> 已知做过兼容和测试的只有 B站 和 YouTube。

> 界面支持中 / 英切换：左上角有 `中文` / `EN` 两个按钮。切到英文后，按钮名分别是
> `Download video` / `Download audio`、`Change folder`（改保存路径）、`Shut down`（关闭服务），
> 登录按钮未登录时是 `Log in to Bilibili`、登录成功后变成 `Switch account`。

## 特点

- **网页界面** — 启动后在浏览器打开 `http://127.0.0.1:8791`，粘贴链接就行，不用跟命令行打交道
- **视频 / 音频分两栏** — 左边贴视频链接下 MP4（自动带原声），右边贴音频链接只留声音，两边共用一个保存目录
- **画质可选** — 最佳 / 1080p / 720p / 480p / 360p，容器可选 MP4 或 MKV
- **批量下载** — 一次贴多条链接，逐条处理，失败不影响后面的
- **自动转格式** — 音频默认 WAV（无压缩），也可以选 MP3
- **中 / 英双语界面** — 左上角 `中文` / `EN` 一键切换
- **B站 登录** — 内置「登录 B站」按钮，扫码或密码登录后自动保存，能下高码率音轨
- **零依赖** — 首次运行自动下载 yt-dlp 与 ffmpeg，之后完全离线可用
- **会复用已有的引擎** — 如果你电脑里已经装了 ffmpeg / yt-dlp（PATH、注册表 App Paths、`C:\ffmpeg\bin`、Scoop、Chocolatey、WinGet 等），程序会直接拿来用，不会再下那 120 MB
- **纯本地** — 没有任何服务器，不联网除下载本身，不上传任何东西

## 视频下载说明

- 视频默认**带原声**：B站走音轨合并，YouTube 会挑 H.264 + AAC 的组合再合并，这样塞进 MP4
  之后 Windows 自带播放器和大多数剪辑软件都能直接放（如果按默认选到 AV1 + Opus，播放器往往黑屏没声音）。
- 想要更高画质就选 MKV：MP4 容器放不下的编码（比如 AV1、VP9、Opus）MKV 都装得下，但通用播放器支持不如 MP4。
- 画质选「最佳」时，实际下到多高取决于视频本身和你的登录状态（B站 高清要登录）。
- 下载进度条会显示百分比和当前阶段（下载 / 合并 / 转码），比旧版只有一行日志直观。

## 快速开始

1. 下载 Release 里的 `MediaDL-v3.0.0-win64.zip`，解压到任意目录 —— 解压一次就够，里面的文件直接摊在眼前

> 关掉网页（所有标签都关掉）后，服务几秒内会自己退出，不会留在后台占着。
> 浏览器崩了、没来得及通知时，最多 90 秒没有页面连接也会自动退出。
2. 双击 `MediaDL.exe` 就能跑，不需要安装、不需要 Python
3. 浏览器自动打开界面（没有的话手动访问 `http://127.0.0.1:8791`）
4. 要视频就贴左栏点「下载视频」，要音频就贴右栏点「下载音频」

首次启动会花一两分钟下载 yt-dlp 和 ffmpeg（约 120 MB），界面顶部有进度条，之后就不再需要了。

> 如果你电脑里已经装了 ffmpeg / yt-dlp，程序会自动检测并直接使用，跳过下载。
> 检测顺序：程序自己的 `bin\` → 注册表 `App Paths` → `PATH` → `C:\ffmpeg\bin`、
> `C:\Program Files\ffmpeg\bin`、Scoop `shims`、Chocolatey `bin`、WinGet `Links`。
> 界面上「引擎：」那行会写明每个组件是从哪找到的。

## 包内有什么

| 文件 | 作用 |
| --- | --- |
| `MediaDL.exe` | 主程序，双击即用，不需要 Python 和任何运行库 |
| `README.md` | 中文说明（本文件） |
| `README_en.md` | 英文说明 / English translation |
| `version_info.txt` | 打包时嵌进 exe 文件属性的版本信息（公司名、产品名、版权） |
| `LICENSE` | MIT 许可证 |
| `icons/deepseek.ico` | 图标源文件，exe 用的就是它 |

## 登录 B站（可选但推荐）

不登录也能下，但部分视频的高码率音轨、1080p 以上画质需要登录。

1. 点「登录 B站」，会弹出一个独立的浏览器窗口
2. 扫码或账号密码登录
3. 回到主界面点「保存登录信息」，看到「已登录 B站（N 条）」就成了

登录态保存在本机 `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt`，**不会**上传到任何地方。
想换账号就点「重新登录 B站」。

> 说明：登录用的是独立的浏览器配置目录（`%LOCALAPPDATA%\AudioDL\bili_profile`），
> 跟你日常用的 Edge / Chrome 完全隔离，不会动你的浏览记录和已登录的网站。

## 文件位置

> 运行时目录沿用 2.x 时代的名字 `AudioDL`，不跟着项目改成 MediaDL —— 这样从旧版升级上来，
> 登录态、设置、已经下载好的 yt-dlp / ffmpeg 都还在原处，不用重新弄。

| 东西 | 位置 |
| --- | --- |
| 下载的视频 / 音频 | 默认 `C:\Users\<你>\Downloads`，可点「改保存路径」 |
| 运行时数据 | `%LOCALAPPDATA%\AudioDL\` |
| yt-dlp / ffmpeg | `%LOCALAPPDATA%\AudioDL\bin\` |
| B站 登录信息 | `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt` |
| 日志 | `%LOCALAPPDATA%\AudioDL\MediaDL.log` |

## 系统要求

- Windows 10 / 11，64 位
- 能访问目标网站的网络（YouTube 需要自己解决网络问题，工具不提供）
- 不需要安装 Python、ffmpeg 或任何东西

## 常见问题

**Windows 提示「已保护你的电脑」？**
这个 exe 没有买代码签名证书（一张证书年费几百到几千），所以 Windows SmartScreen 会警告。
点「更多信息」→「仍要运行」即可。源码就在本仓库，可以自己审阅、自己编译。

**改了保存路径，文件夹选择窗口跑到别的窗口后面了？**
旧版（2.2.2 及以前）有这个毛病：后台进程弹出的系统对话框没有前台权。3.0.0 已经修好，
对话框会直接顶到最前面。

**提示 567 / 403 / 下载失败？**
B站 有多个 CDN 节点，个别节点会对某些地区或网络直接拒绝。程序会自动换节点重试，
如果整批都失败，多半是登录态过期，重新「登录 B站」一次。

**提示视频已被删除 / 地区限制？**
`yt-dlp` 报 `This video may be deleted or geo-restricted`，通常是视频被删、仅作者可见，
或者在你的地区不可用——不是工具的问题。B站 的部分视频对海外 IP 会直接拒绝。

**下下来的视频播放器放不了？**
先看容器的选择：MP4 已经强制 H.264 + AAC，通用性最好；MKV 里可能是 AV1 / VP9 / Opus，需要较新的播放器。

**想改端口？**
改源码里的 `PORT = 8791`，重新编译。

**同时开两个会冲突吗？**
不会。第二个实例检测到端口已占用，会直接用浏览器打开已经运行的那个，然后自己退出。

## 命令行接口

服务跑起来之后也可以用脚本调用：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/ping` | 服务存活与版本 |
| GET | `/api/state` | 当前状态、进度、日志、下载目录、画质设置、cookie 状态 |
| POST | `/api/start` | 开始下载，见下方示例 |
| POST | `/api/outdir` | `{"outdir": "D:\\video"}` 改保存目录（视频音频共用） |
| POST | `/api/pick` | 弹出系统文件夹选择窗口，返回选中的路径 |
| POST | `/api/login/start` | 打开 B站 登录窗口 |
| POST | `/api/login/save` | 保存当前登录信息 |
| POST | `/api/login/close` | 关闭登录窗口 |
| POST | `/api/quit` | 关闭服务 |
| POST | `/api/bye` | 页面关闭时由浏览器发送，几秒后进程退出 |

`/api/start` 的请求体：

```json
{"urls": ["https://www.youtube.com/watch?v=..."], "mode": "video", "quality": "720", "container": "mp4"}
{"urls": ["https://www.bilibili.com/video/BV..."], "mode": "audio", "fmt": "mp3"}
```

- `mode`：`video` 或 `audio`
- `quality`（仅视频）：`best` / `1080` / `720` / `480` / `360`
- `container`（仅视频）：`mp4` / `mkv`
- `fmt`（仅音频）：`wav` / `mp3`

## 自己编译

需要 Python 3.10+：

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

或者手动：

```bash
pip install pyinstaller
pyinstaller --onefile --noconsole --name MediaDL ^
  --icon icons/deepseek.ico --version-file version_info.txt audio_dl.py
```

产物在 `dist\MediaDL.exe`，约 7.4 MB。

> 想再小一点可以在编译前装一个 [UPX](https://upx.github.io/)，PyInstaller 会自动用它压内嵌的
> Python 运行时，体积能再小两三成，代价是启动时多几十毫秒解压，个别杀软也可能对 UPX 壳敏感。

> 注意：编译出来的 exe **不要放在 OneDrive 同步目录里运行**，
> 单文件解包会失败（`Could not create temporary directory`），这是已知限制。

## 技术栈

Python 标准库写成，没有第三方运行时依赖：`http.server` 做界面服务、`urllib` 下载、
自写的最小 WebSocket 客户端走 CDP 读 cookie、`subprocess` 调 yt-dlp 和 ffmpeg。

## 免责声明

本工具仅供个人学习与备份自己有权访问的内容使用。下载的视频、音频版权归原作者及平台所有，
请勿用于二次分发或商业用途。使用者需自行遵守相关平台的服务条款与当地法律。

## License

[MIT](LICENSE)
