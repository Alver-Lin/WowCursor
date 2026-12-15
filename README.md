# WowCursor

WowCursor 是一个 Windows / macOS 桌面键鼠共享客户端。接有键鼠的一台电脑担任主控，另一台电脑连接后即可沿屏幕边缘接管光标和键盘。

## 项目结构

```text
frontend/   # 工作台界面（HTML / CSS / JS）
backend/    # 本机服务、连接协议与系统键鼠接入（Python）
packaging/  # macOS 应用和 Windows 安装程序的构建入口
tests/      # 后端测试
```

## 安装客户端

- Windows 10/11 x64：运行 `WowCursor-1.0.3-Windows-x64-Setup.exe`，安装后从开始菜单打开 WowCursor。安装包自带 Python。如果电脑缺少 WebView2，安装程序会联网安装。
- Apple 芯片 Mac：打开 `WowCursor-1.0.3-macOS-arm64.pkg` 安装。安装程序会先清除旧版 WowCursor，再装入「应用程序」。共享键鼠时请给 WowCursor 授权。
- 启动异常会写入 Windows 的 `%LOCALAPPDATA%\WowCursor\Logs\startup.log` 或 macOS 的 `~/Library/Logs/WowCursor/startup.log`。

## 从源码启动

需要 Python 3.9 或更新版本。两台电脑都使用本项目。

- macOS 可以双击 `启动 WowCursor.command`，或在本目录运行 `.venv/bin/python -m backend`。从源码运行时，辅助功能和输入监控里允许的是终端或 Python。
- Windows 可以双击 `启动 WowCursor.cmd`，或在本目录运行 `.venv\Scripts\python.exe -m backend`。

双击启动脚本时会在首次运行创建项目内虚拟环境并安装依赖。手动安装可用 `python3 -m venv .venv`，然后用虚拟环境的 Python 运行 `-m pip install -r requirements.txt`。在 Windows 可用 `py -3 -m venv .venv` 创建环境。

## 使用

启动后直接进入工作台。

1. 在接有键鼠的电脑上点击「启动主控」。共享连接默认使用 TCP 24810。
2. 在被控端填写主控端显示的本机地址和配对码，然后点击「连接主控」。两台电脑需要在彼此可达的局域网内。
3. 两台电脑连接成功后，点击「屏幕布局」区域，拖动被控屏幕，把它放到主控屏幕的一侧。两块屏幕需要共用一段边缘。点击「应用布局」后，两端会显示同一排列。
4. 把鼠标推向两块屏幕相接的那一段边缘。反向移出目标屏幕即可返回，也可以在主控键盘同时按 Ctrl、Alt（Mac 上是 Option）和 Esc。点击「停止主控」或关闭窗口结束会话。

在 Windows 新增键盘映射时，可在 macOS 一栏点击「⌘ Command」，再按字母键。例如按 A 即可录入 ⌘A。

跨系统控制时，默认将复制、粘贴、剪切、撤销、全选、查找和保存的 Ctrl 组合与 Mac 的 ⌘ 组合双向转换。例如 Windows 主控的 Ctrl+A、Ctrl+F、Ctrl+S 分别触发 Mac 的 ⌘A、⌘F、⌘S。

Windows 控制 Mac 时，单按 F1–F12 触发 Mac 的亮度、调度中心、聚焦搜索、听写、勿扰、播放和音量操作。若 Mac 开启了「将 F1、F2 等键用作标准功能键」，或按键时带有 Ctrl、Alt、Shift 或 Win，客户端会转发标准功能键。光标回到 Windows 后，按键交回 Windows 本机处理。

两端都升级并重新连接后，在任一端新复制的文字、截图和本地文件都会同步到另一端。收到文件后，在 Finder 或资源管理器中打开目标文件夹并粘贴。大文件请等连接面板的接收提示消失后再粘贴。粘贴文件前保持接收端 WowCursor 打开。文件夹可先压缩再复制。若 macOS 弹出剪贴板访问提示，请允许 WowCursor 读取。

单次最多传输 64 个普通文件，合计最多 1 GiB。两端都需要支持 1 GiB 才能使用这个额度。与支持剪贴板同步的旧版连接时，普通文件单次合计最多 128 MiB。文字和截图各自的单次同步上限为 128 MiB。

macOS 需要在「系统设置 → 隐私与安全性 → 设备控制和数据访问」打开 WowCursor 的开关。这个开关只对下一次启动生效，打开后要完全退出客户端再重新打开。Windows 用作被控时，输入注入受 Windows 自身的进程权限限制。

## 实现

- `frontend/` 提供工作台界面；`backend/` 的 FastAPI 服务通过 `/assets` 挂载这些静态文件，并在 macOS 的 WebKit 窗口或 Windows 的 WebView2 窗口中呈现。
- 局域网连接使用独立 WSS 服务。每次启动主控都会生成临时证书和配对码。被控校验证书指纹后才提交配对密钥。
- 主控用屏幕位置判定跨屏，并在远控期间将鼠标位移累加为对方坐标。被控把鼠标和物理键位消息转换成本机输入。退出远控或断线时会释放被控端持有的键和鼠标按钮。
- Windows 走低级输入钩子和 `SendInput`，macOS 走 Quartz Event Tap 和 `CGEventPost`。本项目使用独立消息格式。
- 当前支持两台电脑、每台主显示器、键盘常用物理键位、鼠标移动、常用按钮及滚动。剪贴板通过同一条配对连接分块传输，断开后停止同步。

运行 `python -m backend --preview` 可在浏览器预览本机界面。运行 `python -m unittest discover -s tests -v` 可验证真实 TLS 回环连接与模拟键鼠。

## 重新打包

- macOS：在 Python 3.12 虚拟环境中运行 `python -m pip install -r requirements.txt "pyinstaller>=6.11,<7"`，再运行 `./packaging/build_macos.sh`，输出正式版 `.pkg`。
- Windows x64 安装包可在 macOS 或 Windows 上构建。安装 NSIS 3 并将 `makensis` 加入 PATH，在构建环境中运行 `python -m pip install uv distlib` 和 `python packaging/build_windows.py`，输出 `Setup.exe`。

安装包输出到 `dist/`。Windows 工作流会静默安装打包产物，启动桌面窗口，读取状态并验证退出。
