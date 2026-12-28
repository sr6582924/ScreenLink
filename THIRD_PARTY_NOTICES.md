# 第三方组件与许可证

ScreenLink 的 Windows 发行包包含动态加载的 Qt 6.12.1、PySide6 Essentials 6.12.1 和 Shiboken6 6.12.1。这些组件在本项目发行包中依据 GNU LGPL v3 提供。发行页的 `third-party-notices.zip` 包含 LGPL v3、GPL v3 及随构建依赖提供的许可文本和声明。

## 库源码

| 组件 | 对应版本的源码 |
| --- | --- |
| Qt Base 6.12.1 | [Qt 官方源码](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtbase-everywhere-src-6.12.1.tar.xz) |
| Qt SVG 6.12.1 | [Qt 官方源码](https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/qtsvg-everywhere-src-6.12.1.tar.xz) |
| PySide6 与 Shiboken6 6.12.1 | [Qt for Python 官方源码](https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/pyside-setup-everywhere-src-6.12.1.tar.xz) |
| OpenCV Python Headless 5.1.0.95 | [源码发行包及构建脚本](https://pypi.org/project/opencv-python-headless/5.1.0.95/#files) · [OpenCV 5.1.0](https://github.com/opencv/opencv/releases/tag/5.1.0) · [OpenCV 第三方组件](https://github.com/opencv/opencv_3rdparty) · [FFmpeg 9.0.2 上游源码](https://ffmpeg.org/releases/ffmpeg-9.0.2.tar.xz) |

可按 [README](README.md#启动和设置) 的源码启动步骤，在独立 Python 虚拟环境中用兼容的自建 Qt、PySide6、Shiboken6 或 OpenCV 替换对应的库，然后运行 `python -m screenlink`。Windows 上这些库位于虚拟环境的 `Lib/site-packages/PySide6`、`Lib/site-packages/shiboken6` 和 `Lib/site-packages/cv2`。允许为调试修改后的库而对发行包进行必要的逆向工程。

具体第三方软件和模型的权利由各自许可规定。OCR 使用 RapidOCR 与 ONNX Runtime，中英离线翻译使用 CTranslate2、SentencePiece 及按需下载的 Argos 模型。此说明适用于其中的第三方组件。
