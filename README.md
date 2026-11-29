# AudioDL

> 一个跑在自己电脑上的音频下载器：粘贴 B站 / YouTube 链接，自动转成 WAV 或 MP3。
> 单文件 exe，免安装、免 Python、免配置。

**中文** | [English](README_en.md)

> 界面支持中 / 英切换：左上角有 `中文` / `EN` 两个按钮。切到英文后，按钮名分别是
> `Start extracting`（开始提取音频）、`Change folder`（改保存路径）、`Shut down`（关闭服务），
> 登录按钮未登录时是 `Log in to Bilibili`、登录成功后变成 `Switch account`。

## 特点

- **网页界面** — 启动后在浏览器打开 `http://127.0.0.1:8791`，粘贴链接就行，不用跟命令行打交道
- **批量下载** — 一次贴多条链接，逐条处理，失败不影响后面的
- **自动转格式** — 默认 WAV（无压缩），也可以选 MP3
- **中 / 英双语界面** — 左上角 `中文` / `EN` 一键切换，英文界面下按钮叫 `Start extracting` 等
- **B站 登录** — 内置「登录 B站」按钮（英文界面下是 `Log in to Bilibili`），扫码或密码登录后自动保存，能下高码率音轨
- **零依赖** — 首次运行自动下载 yt-dlp 与 ffmpeg，之后完全离线可用
- **会复用已有的引擎** — 如果你电脑里已经装了 ffmpeg / yt-dlp（PATH、注册表 App Paths、`C:\ffmpeg\bin`、Scoop、Chocolatey、WinGet 等），程序会直接拿来用，不会再下那 120 MB
- **纯本地** — 没有任何服务器，不联网除下载本身，不上传任何东西

## 快速开始

1. 下载 Release 里的 `AudioDL-v2.2.2-win64.zip`，解压到任意目录 —— 解压一次就够，里面的文件直接摊在眼前

> 关掉网页（所有标签都关掉）后，服务几秒内会自己退出，不会留在后台占着。
> 浏览器崩了、没来得及通知时，最多 90 秒没有页面连接也会自动退出。
2. 双击 `AudioDL.exe` 就能跑，不需要安装、不需要 Python
3. 浏览器自动打开界面（没有的话手动访问 `http://127.0.0.1:8791`）
4. 把视频链接粘进输入框，点「开始提取音频」

首次启动会花一两分钟下载 yt-dlp 和 ffmpeg（约 120 MB），界面顶部有进度条，之后就不再需要了。

> 如果你电脑里已经装了 ffmpeg / yt-dlp，程序会自动检测并直接使用，跳过下载。
> 检测顺序：程序自己的 `bin\` → 注册表 `App Paths` → `PATH` → `C:\ffmpeg\bin`、
> `C:\Program Files\ffmpeg\bin`、Scoop `shims`、Chocolatey `bin`、WinGet `Links`。
> 界面上「引擎：」那行会写明每个组件是从哪找到的。

## 包内有什么

| 文件 | 作用 |
| --- | --- |
| `AudioDL.exe` | 主程序，双击即用，不需要 Python 和任何运行库 |
| `README.md` | 中文说明（本文件） |
| `README_en.md` | 英文说明 / English translation |
| `version_info.txt` | 打包时嵌进 exe 文件属性的版本信息（公司名、产品名、版权） |
| `LICENSE` | MIT 许可证 |
| `icons/deepseek.ico` | 图标源文件，exe 用的就是它 |

## 登录 B站（可选但推荐）

不登录也能下，但部分视频的高码率音轨需要登录。

1. 点「登录 B站」，会弹出一个独立的浏览器窗口
2. 扫码或账号密码登录
3. 回到主界面点「保存登录信息」，看到「已登录 B站（N 条）」就成了

登录态保存在本机 `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt`，**不会**上传到任何地方。
想换账号就点「重新登录 B站」。

> 说明：登录用的是独立的浏览器配置目录（`%LOCALAPPDATA%\AudioDL\bili_profile`），
> 跟你日常用的 Edge / Chrome 完全隔离，不会动你的浏览记录和已登录的网站。

## 文件位置

| 东西 | 位置 |
| --- | --- |
| 下载的音频 | 默认 `C:\Users\<你>\Downloads`，可点「改保存路径」 |
| 运行时数据 | `%LOCALAPPDATA%\AudioDL\` |
| yt-dlp / ffmpeg | `%LOCALAPPDATA%\AudioDL\bin\` |
| B站 登录信息 | `%LOCALAPPDATA%\AudioDL\bilibili_cookies.txt` |
| 日志 | `%LOCALAPPDATA%\AudioDL\server.log` |

## 系统要求

- Windows 10 / 11，64 位
- 能访问 B站 / YouTube 的网络（YouTube 需要自己解决网络问题，工具不提供）
- 不需要安装 Python、ffmpeg 或任何东西

## 常见问题

**Windows 提示「已保护你的电脑」？**
这个 exe 没有买代码签名证书（一张证书年费几百到几千），所以 Windows SmartScreen 会警告。
点「更多信息」→「仍要运行」即可。源码就在本仓库，可以自己审阅、自己编译。

**提示 567 / 403 / 下载失败？**
B站 有多个 CDN 节点，个别节点会对某些地区或网络直接拒绝。程序会自动换节点重试，
如果整批都失败，多半是登录态过期，重新「登录 B站」一次。

**提示视频已被删除？**
`yt-dlp` 报 `This video may be deleted or geo-restricted`，通常是视频被删、仅作者可见，
或者在你的地区不可用——不是工具的问题。

**想改端口？**
改源码里的 `PORT = 8791`，重新编译。

**同时开两个会冲突吗？**
不会。第二个实例检测到端口已占用，会直接用浏览器打开已经运行的那个，然后自己退出。

## 命令行接口

服务跑起来之后也可以用脚本调用：

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| GET | `/api/ping` | 服务存活与版本 |
| GET | `/api/state` | 当前状态、日志、下载目录、cookie 状态 |
| POST | `/api/start` | `{"urls": ["..."], "fmt": "wav"}` 开始下载 |
| POST | `/api/outdir` | `{"path": "D:\\music"}` 改保存目录 |
| POST | `/api/login/start` | 打开 B站 登录窗口 |
| POST | `/api/login/save` | 保存当前登录信息 |
| POST | `/api/login/close` | 关闭登录窗口 |
| POST | `/api/quit` | 关闭服务 |
| POST | `/api/bye` | 页面关闭时由浏览器发送，几秒后进程退出 |

## 自己编译

需要 Python 3.10+：

```powershell
# Windows
powershell -ExecutionPolicy Bypass -File .\build.ps1
```

或者手动：

```bash
pip install pyinstaller
pyinstaller --onefile --noconsole --name AudioDL ^
  --icon icons/deepseek.ico --version-file version_info.txt audio_dl.py
```

产物在 `dist\AudioDL.exe`。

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
