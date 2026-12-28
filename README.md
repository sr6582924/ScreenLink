# ScreenLink

用一套键鼠在同一局域网内操作一台 Mac 和一台 Windows 电脑。两边都能发起控制，文字和文件也能双向复制粘贴。

## 下载

- **Windows x64**。下载 [ScreenLink.exe](https://github.com/sr6582924/ScreenLink/releases/latest/download/ScreenLink.exe)，双击即可运行，无需安装 Python 或编译。
- **macOS（Apple 芯片）**。下载 [ScreenLink-macOS.zip](https://github.com/sr6582924/ScreenLink/releases/latest/download/ScreenLink-macOS.zip)，解压后将 `ScreenLink.app` 拖到「应用程序」并打开。Intel Mac 可查看下方的源码打包说明。

[发行记录和校验文件](https://github.com/sr6582924/ScreenLink/releases/latest) · [第三方组件与许可证](THIRD_PARTY_NOTICES.md)

## 快速开始

1. 在两台电脑上分别下载并运行对应的客户端。
2. 双击客户端，点桌面浮标打开设置。在局域网设备列表中选中另一台电脑。
3. 两端核对校验值并确认，再设置对方屏幕的方向。把鼠标推到本机主屏幕对应的边缘即可切换。

ScreenLink 还支持框选截屏、离线中英文文字识别和中英互译。截屏可以单独使用。

## 打包客户端

在目标系统上进入项目目录运行对应脚本。打包机需要 Python 3.11 或更新版本。脚本会创建隔离的构建环境并安装依赖。打包后的客户端可独立启动。

| 打包系统 | 命令 | 产物 |
| --- | --- | --- |
| Windows | `py -3 build_win.py` | `dist/windows/ScreenLink.exe` |
| macOS | `python3 build_mac.py` | `dist/macos/ScreenLink.app` 及 `ScreenLink-macOS.zip` |

已经在当前 Python 环境装好 `requirements-build.txt` 时，可传 `--use-current-python` 复用该环境。Mac 默认按当前 Python 的架构打包，请在目标架构下运行 Python。持有 Apple 代码签名身份时，可传 `--sign-identity "身份名称"`。脚本目前未配置公证。

可以用 `--output-dir dist/custom` 指定项目内的输出目录。打包或替换 Windows 客户端时，可从旧版浮标的右键菜单退出旧版。

## 启动和设置

双击对应平台的客户端。屏幕上会出现一个可拖动的浮动按钮，点击打开设置，右键可以退出。关闭设置窗口后，浮动按钮和共享连接会继续运行。配对成功后，浮标会显示绿色圆点。

也可以从源码启动。在各自的终端进入包含本文件的目录。Mac 可以使用 [Python 官方安装包](https://www.python.org/downloads/macos/)。

**Windows PowerShell**

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m screenlink
```

**macOS 终端**

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m screenlink
```

下次启动只需执行对应平台的最后一行。每台电脑各自创建虚拟环境，复制项目时可以跳过 `.venv`。

## 配对和切屏

1. 两台电脑连接同一个 Wi-Fi 或有线局域网，并打开新版 ScreenLink。设置页会显示本机随机设备名和 IPv4 地址。在「局域网设备」列表选中另一台电脑并点击连接，也可以直接双击设备。
2. 如果列表里没有对方，在设置页输入对方显示的 IPv4 地址，再点「通过 IP 连接」。对方同样需要打开新版客户端。
3. 核对两端显示的校验值一致，再在两端分别点击「一致，允许连接」。如果接收方设置了连接密码，发起方此时还需输入密码。可以在设置里用「设置本机连接密码」启用 8–128 字符的密码，仅应用于别人连到本机时。
4. 在任一台选择对方屏幕的位置。另一台会自动调整为相反方向。比如 Windows 在 Mac 的右侧，Mac 选「右」后，Windows 会显示 Mac 在「左」。
5. 把指针移过所选主屏幕的边缘，键鼠就会转到对方。从进入的那一侧滑回来，或按 `F12`（部分 Mac 键盘是 `Fn+F12`）即可返回本机。将按住的鼠标键松开后再跨屏。跨系统控制时，Windows 的 `Ctrl` 对应 Mac 的 `⌘`。

首次启用 Mac 键鼠时，在「系统设置 → 隐私与安全性」为 ScreenLink 开启「辅助功能」和「输入监控」，然后重开客户端。从源码运行时，授权对象可能显示为终端或 Python。如果 macOS 提示访问本地网络，选择允许。Windows 若显示防火墙提示，允许专用网络访问。客户端使用 UDP `47832` 发现设备、TCP `47831` 建立连接。Windows 桌面上的普通应用可接收远端输入，提权窗口和登录界面有系统限制。

Mac 的 ScreenLink 设置页右上角有「权限检测」。点权限旁边的「打开」会跳到对应的系统设置页。返回 ScreenLink 时会重新检测，也可以手动点「重新检测」；若系统开关已开启但状态尚未更新，请从浮标菜单退出 ScreenLink，再打开同一份 App。

## 跨机粘贴

- **文本**：像平时一样复制，到另一台电脑的目标应用按 `⌘V` 或 `Ctrl+V`。可传输纯文本，单次最多 128 KiB。
- **文件**：在 Finder 或文件资源管理器中复制文件，等对方窗口显示「文件已就绪」，再在对方的目标文件夹里粘贴。可同时复制多个普通文件，单次最多 128 个、合计最多 8 GiB。文件夹、符号链接和剪切移动暂不支持。
- **浮标进度**：传文件时，浮标以 `↑` 显示发送、`↓` 显示接收的进度。双向同时传输会显示两条进度。接收端浮标显示「可粘贴」后，就能在目标文件夹粘贴。
- 收到的文件需要先保存在本地缓存，原生粘贴时会从缓存复制到目标目录。Windows 的缓存位于 `%LOCALAPPDATA%\ScreenLink\Received`，Mac 位于 `~/Library/Application Support/ScreenLink/Received`。确认目标位置里的文件已经粘贴成功后，可以手动清理缓存。

配对后的键鼠和剪贴板数据通过 TLS 连接在两台电脑之间传输。连接密码在核对两端身份后才通过加密连接发送，本地保存的是带盐的验证值。一旦配对，新的纯文本和文件复制操作会发送给对方，断开后停止共享。当前支持两台电脑各使用一个主屏幕。

## 框选截屏

在浮标的右键菜单或设置页点「框选截屏」，也可以按全局快捷键。Windows 默认是 `Ctrl+Shift+4`，Mac 默认是 `⌘⌥4`。使用截屏无需配对。

在任一显示器上拖出一个矩形，松手打开预览。一次框选范围在同一块显示器内。按 `Esc` 或右键可以取消框选。

- 点「保存图片」可选位置，将截图保存为 PNG。
- 点「提取文字」可在本机识别截图中的中英文。原文可以编辑、选中和复制。
- 在原文中选择一段文字并点「翻译」。默认根据选中的原文自动选择中译英或英译中，也可手动选择方向。未选中文字时翻译全文。分隔线会按原样保留，遇到无法可靠翻译的内容时会提示并保留原文。每个方向首次需要下载离线模型，下载后在本机翻译。原文和译文可以分别复制。

在设置的「截屏」区点击快捷键输入框，按下新的组合键并点「应用」。清空输入框并应用可以关闭全局快捷键。Mac 首次使用时，需要在「隐私与安全性 → 屏幕与系统音频录制」中授权 ScreenLink，或授权启动源码的终端，再重开程序。

## 常见问题

- **发现列表里没有对方**。确认两台电脑在同一局域网。可以直接输入对方设置页显示的 IPv4 地址。
- **Mac 仍提示键鼠权限**。在 ScreenLink 设置中点「权限检测」，检查哪项未通过。系统设置里的授权对象应当是正在运行的那份客户端。授权后从浮标菜单退出，再打开同一份 App。
- **更新后提示下载翻译模型**。中译英与英译中各用一份模型。Windows 模型目录为 `%LOCALAPPDATA%\ScreenLink\Translation`，Mac 为 `~/Library/Application Support/ScreenLink/Translation`。已安装的 `en_zh-1_9` 和 `zh_en-1_9` 文件夹可供新版本使用。

## 检查

```sh
python -m unittest discover -s tests -v
```

测试使用本机回环连接，检查两端确认、密码是否正确、四个边缘的坐标换算、控制权切换、修饰键映射和双向文本与文件传输。Mac 与 Windows 真机联测时，可分别从设备列表和对方 IP 发起连接，再验证双向切屏、文本和文件粘贴。
