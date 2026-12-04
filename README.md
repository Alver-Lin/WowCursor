# WowCursor

WowCursor 是一个 Windows / macOS 桌面键鼠共享客户端。接有键鼠的一台电脑担任主控，另一台电脑连接后即可沿屏幕边缘接管光标和键盘。

## 启动客户端

需要 Python 3.9 或更新版本。两台电脑都使用本项目。

- macOS 可以双击 `启动 WowCursor.command`，或在本目录运行 `.venv/bin/python -m wowcursor`。
- Windows 可以双击 `启动 WowCursor.cmd`，或在本目录运行 `.venv\Scripts\python.exe -m wowcursor`。桌面窗口使用 Edge WebView2。

双击启动脚本时会在首次运行创建项目内虚拟环境并安装依赖。手动安装可用 `python3 -m venv .venv`，然后用虚拟环境的 Python 运行 `-m pip install -r requirements.txt`。在 Windows 可用 `py -3 -m venv .venv` 创建环境。

## 使用

启动后直接进入工作台。

1. 在接有键鼠的电脑上点击「启动主控」。共享连接默认使用 TCP 24810。
2. 在被控端填写主控端显示的本机地址和配对码，然后点击「连接主控」。两台电脑需要在彼此可达的局域网内。
3. 两台电脑连接成功后，点击「屏幕布局」区域，拖动被控屏幕，把它放到主控屏幕的一侧。两块屏幕需要共用一段边缘。点击「应用布局」后，两端会显示同一排列。
4. 把鼠标推向两块屏幕相接的那一段边缘。反向移出目标屏幕即可返回，也可以在主控键盘同时按 Ctrl、Alt（Mac 上是 Option）和 Esc。点击「停止主控」或关闭窗口结束会话。

macOS 需要在「系统设置 → 隐私与安全性 → 辅助功能」允许启动客户端的终端或 Python。用作主控时还需「输入监控」。如果系统要求重启应用，请关掉客户端再打开。Windows 用作被控时，输入注入受 Windows 自身的进程权限限制。

## 实现

- 本机界面由 FastAPI 提供，pywebview 将它呈现在原生桌面窗口中。
- 局域网连接使用独立 WSS 服务。每次启动主控都会生成临时证书和配对码。被控校验证书指纹后才提交配对密钥。
- 主控用屏幕位置判定跨屏，并在远控期间将鼠标位移累加为对方坐标。被控把鼠标和物理键位消息转换成本机输入。退出远控或断线时会释放被控端持有的键和鼠标按钮。
- Windows 走低级输入钩子和 `SendInput`，macOS 走 Quartz Event Tap 和 `CGEventPost`。本项目使用独立消息格式。
- 当前支持两台电脑、每台主显示器、键盘常用物理键位、鼠标移动、常用按钮及滚动。多屏拓扑、媒体键、触控板手势和剪贴板同步暂未实现。

运行 `python -m wowcursor --preview` 可在浏览器预览本机界面。运行 `python -m unittest discover -s tests -v` 可验证真实 TLS 回环连接与模拟键鼠。
