from datetime import datetime
from pathlib import Path
import queue
import threading

from PySide6.QtCore import QBuffer, QIODevice, QSaveFile, QSettings, QStandardPaths, QTimer, Qt, Signal
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox,
                               QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout)

from .text_tools import TranslationModelRequired, detect_source_language, recognize, translate_text


class ImagePreview(QLabel):
    def __init__(self, image):
        super().__init__()
        self.image = image
        self.image.setDevicePixelRatio(1)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumHeight(108)
        self.setMaximumHeight(360)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Expanding)
        self.setObjectName("captureImage")
        self.setAccessibleName("截屏预览")

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setPixmap(self.image.scaled(self.contentsRect().size(), Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))


def _run_job(results, operation, arguments, report_download):
    try:
        if report_download:
            value = operation(*arguments, notify=lambda percent: results.put(("progress", percent)))
        else:
            value = operation(*arguments)
        results.put(("ok", value))
    except TranslationModelRequired:
        results.put(("model", None))
    except Exception as error:
        results.put(("error", str(error)))


class CapturePreview(QDialog):
    saved = Signal(str)

    def __init__(self, image):
        super().__init__()
        self.setWindowTitle("ScreenLink 截屏预览")
        self.setMinimumSize(520, 380)
        self.resize(680, 530)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.image = image
        self.preferences = QSettings()
        self.results = queue.SimpleQueue()
        self.job = None
        self.poll = QTimer(self)
        self.poll.setInterval(55)
        self.poll.timeout.connect(self._poll_result)
        self.setStyleSheet("""
            CapturePreview { background: #f0f5f3; }
            QLabel { color: #17323e; }
            QLabel#captureImage { background: #192e37; border: 1px solid #1b3039; border-radius: 8px; }
            QPlainTextEdit, QPushButton, QComboBox {
                color: #17323e; background: white; padding: 6px 9px;
                border: 1px solid #d8e5e0; border-radius: 7px;
            }
            QPushButton:hover { background: #e6f3ed; }
            QPushButton:disabled, QComboBox:disabled { color: #718289; background: #edf2f0; }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 12)
        layout.addWidget(ImagePreview(image), 3)
        actions = QHBoxLayout()
        dimensions = QLabel(f"{image.width()} × {image.height()} 像素")
        actions.addWidget(dimensions, 1)
        self.save_button = self._button("保存图片", self._save)
        self.ocr_button = self._button("提取文字", self._recognize)
        actions.addWidget(self.ocr_button)
        actions.addWidget(self.save_button)
        layout.addLayout(actions)

        text_columns = QHBoxLayout()
        source_column, translation_column = QVBoxLayout(), QVBoxLayout()
        self.source = QPlainTextEdit()
        self.source.setAccessibleName("原文")
        self.source.setPlaceholderText("提取后可编辑或选择文字")
        self.translation = QPlainTextEdit()
        self.translation.setAccessibleName("译文")
        self.translation.setReadOnly(True)
        self.copy_source = self._button("复制原文", lambda: self._copy(self.source, "原文"))
        self.copy_translation = self._button("复制译文", lambda: self._copy(self.translation, "译文"))
        for column, name, editor, copy in ((source_column, "原文", self.source, self.copy_source),
                                           (translation_column, "译文", self.translation, self.copy_translation)):
            column.addWidget(QLabel(name))
            column.addWidget(editor, 1)
            column.addWidget(copy, 0, Qt.AlignmentFlag.AlignLeft)
            text_columns.addLayout(column, 1)
        layout.addLayout(text_columns, 2)

        bottom = QHBoxLayout()
        self.status = QLabel("选中文字可只翻译选区。")
        self.status.setWordWrap(True)
        self.direction = QComboBox()
        self.direction.setAccessibleName("翻译方向")
        self.direction.addItem("自动识别中英文", (None, None))
        self.direction.addItem("英语 → 中文", ("en", "zh"))
        self.direction.addItem("中文 → 英语", ("zh", "en"))
        self.translate_button = self._button("翻译", self._translate)
        for widget in (self.status, self.direction, self.translate_button):
            bottom.addWidget(widget, 1 if widget is self.status else 0)
        layout.addLayout(bottom)
        self.source.textChanged.connect(self._update_actions)
        self.translation.textChanged.connect(self._update_actions)
        self._update_actions()

    def _button(self, text, callback):
        button = QPushButton(text, self)
        button.setAutoDefault(False)
        button.clicked.connect(callback)
        return button

    @staticmethod
    def _selected_or_all(editor):
        cursor = editor.textCursor()
        if cursor.hasSelection():
            return cursor.selectedText().replace("\u2029", "\n").strip()
        return editor.toPlainText().strip()

    def _copy(self, editor, label):
        text = self._selected_or_all(editor)
        if text:
            QApplication.clipboard().setText(text)
            self.status.setText(f"已复制{label}")

    def _update_actions(self):
        busy = self.job is not None
        source_ready = bool(self.source.toPlainText().strip())
        self.ocr_button.setEnabled(not busy)
        self.direction.setEnabled(not busy)
        self.translate_button.setEnabled(source_ready and not busy)
        self.copy_source.setEnabled(source_ready)
        self.copy_translation.setEnabled(bool(self.translation.toPlainText().strip()))

    def _recognize(self):
        buffer = QBuffer()
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly) or not self.image.save(buffer, "PNG"):
            self.status.setText("无法读取截图。")
            return
        self.source.setReadOnly(True)
        self._start_job("ocr", recognize, (bytes(buffer.data()),), "正在识别文字…")

    def _translate(self):
        text = self._selected_or_all(self.source)
        if not text:
            self.status.setText("请选择要翻译的文字。")
            return
        source, target = self.direction.currentData()
        if source is None:
            source = detect_source_language(text)
            if source is None:
                self.status.setText("原文中没有可识别的中英文。请先检查提取结果。")
                return
            target = "en" if source == "zh" else "zh"
        self._start_job("translation", translate_text, (text, source, target), "正在翻译…")

    def _start_job(self, kind, operation, arguments, status, *, report_download=False):
        self.job = kind, operation, arguments
        self.status.setText(status)
        self._update_actions()
        threading.Thread(target=_run_job, args=(self.results, operation, arguments, report_download), daemon=True).start()
        self.poll.start()

    def _poll_result(self):
        try:
            result, value = self.results.get_nowait()
            while result == "progress":
                self.status.setText(f"正在下载翻译模型 · {value}%" if value < 100 else "正在翻译…")
                result, value = self.results.get_nowait()
        except queue.Empty:
            return
        self.poll.stop()
        kind, operation, arguments = self.job
        self.job = None
        self.source.setReadOnly(False)
        self._update_actions()
        if result == "model":
            choice = QMessageBox.question(self, "下载离线翻译模型",
                                          "此翻译方向需要首次下载约 75 MB 的模型。现在下载吗？")
            if choice == QMessageBox.StandardButton.Yes:
                self._start_job(kind, operation, (*arguments, True), "正在下载翻译模型…", report_download=True)
            else:
                self.status.setText("已取消下载。")
        elif result == "error":
            self.status.setText(f"{'识别' if kind == 'ocr' else '翻译'}失败。{value}")
        elif kind == "ocr":
            if value:
                self.source.setPlainText(value)
                self.status.setText("已提取文字。可编辑，或选择一部分再翻译。")
            else:
                self.status.setText("此区域未识别到文字。")
        else:
            self.translation.setPlainText(value.text)
            if value.kept_original_lines:
                self.status.setText(f"{value.kept_original_lines} 行无法可靠翻译，已保留原文。")
            else:
                self.status.setText("翻译完成。")

    def _save(self):
        pictures = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        folder = Path(self.preferences.value("capture/folder", pictures or str(Path.home()), type=str))
        if not folder.is_dir():
            folder = Path.home()
        filename = datetime.now().strftime("ScreenLink-%Y%m%d-%H%M%S.png")
        dialog = QFileDialog(self, "保存截屏", str(folder / filename), "PNG 图像 (*.png)")
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("png")
        while dialog.exec():
            path = Path(dialog.selectedFiles()[0])
            if path.suffix.lower() != ".png":
                QMessageBox.warning(dialog, "文件扩展名", "请使用 .png 扩展名。")
                continue
            output = QSaveFile(str(path))
            if output.open(QIODevice.OpenModeFlag.WriteOnly) and self.image.save(output, "PNG") and output.commit():
                self.preferences.setValue("capture/folder", str(path.parent))
                self.status.setText(f"已保存 {path.name}")
                self.saved.emit(str(path))
                return
            output.cancelWriting()
            QMessageBox.warning(dialog, "保存失败", output.errorString())
