from math import ceil, floor
import sys

from PySide6.QtCore import QObject, QPoint, QRect, QSettings, QTimer, Qt, Signal
from PySide6.QtGui import QColor, QCursor, QGuiApplication, QPainter, QPen, QRegion
from PySide6.QtWidgets import QMessageBox, QWidget

from .capture_preview import CapturePreview
from .permissions import SCREEN_CAPTURE


def pixel_rectangle(rect, logical_size, pixels):
    scale_x = pixels.width() / logical_size.width()
    scale_y = pixels.height() / logical_size.height()
    left = floor(rect.x() * scale_x)
    top = floor(rect.y() * scale_y)
    right = ceil((rect.x() + rect.width()) * scale_x)
    bottom = ceil((rect.y() + rect.height()) * scale_y)
    return QRect(left, top, right - left, bottom - top).intersected(QRect(QPoint(), pixels))


class Selection(QWidget):
    selected = Signal(object)
    cancelled = Signal()

    def __init__(self, screen, background):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAccessibleName("框选截屏区域")
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.background = background
        self.anchor = None
        self.selection = QRect()
        self.winId()
        self.windowHandle().setScreen(screen)
        self.setGeometry(screen.geometry())

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.drawPixmap(self.rect(), self.background)
        if self.selection.isEmpty():
            painter.fillRect(self.rect(), QColor(6, 16, 22, 104))
        else:
            painter.save()
            painter.setClipRegion(self.visibleRegion().subtracted(QRegion(self.selection)))
            painter.fillRect(self.rect(), QColor(6, 16, 22, 104))
            painter.restore()
            painter.setPen(QPen(QColor("#82f4c0"), 2))
            painter.drawRect(self.selection.adjusted(1, 1, -1, -1))
        hint = "拖动鼠标框选 · Esc 取消"
        if not self.selection.isEmpty():
            pixels = pixel_rectangle(self.selection, self.size(), self.background.size())
            hint = f"{pixels.width()} × {pixels.height()} · 松手预览 · Esc 取消"
        bounds = painter.fontMetrics().boundingRect(hint)
        bubble = QRect((self.width() - bounds.width()) // 2 - 14, 22, bounds.width() + 28, 32)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(15, 39, 48, 235))
        painter.drawRoundedRect(bubble, 8, 8)
        painter.setPen(QColor("#edfdf7"))
        painter.drawText(bubble, Qt.AlignmentFlag.AlignCenter, hint)

    def _position(self, event):
        point = event.position().toPoint()
        return QPoint(min(max(point.x(), 0), self.width() - 1), min(max(point.y(), 0), self.height() - 1))

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
        elif event.button() == Qt.MouseButton.LeftButton:
            self.anchor = self._position(event)
            self.selection = QRect(self.anchor, self.anchor)
            self.update()

    def mouseMoveEvent(self, event):
        if self.anchor is not None:
            self.selection = QRect(self.anchor, self._position(event)).normalized()
            self.update()

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.anchor is None:
            return
        rect = QRect(self.anchor, self._position(event)).normalized()
        self.anchor = None
        if rect.width() < 2 or rect.height() < 2:
            self.selection = QRect()
            self.update()
            return
        self.selected.emit(self.background.copy(pixel_rectangle(rect, self.size(), self.background.size())))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        event.ignore()
        self.cancelled.emit()


class Capture(QObject):
    started = Signal()
    finished = Signal()
    saved = Signal(str)
    permission_required = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.preferences = QSettings()
        self.overlays = []
        self.active = False
        self.pending_preview = False
        self.preview = None
        QGuiApplication.instance().screenRemoved.connect(self._screen_removed)

    def start(self):
        if self.active:
            return
        if self.preview is not None:
            self.preview.showNormal()
            self.preview.raise_()
            self.preview.activateWindow()
            return
        if sys.platform == "darwin" and not SCREEN_CAPTURE.granted():
            self.permission_required.emit((SCREEN_CAPTURE,))
            return
        self.active = True
        self.started.emit()
        QTimer.singleShot(120, self._snapshot)

    def _snapshot(self):
        if not self.active:
            return
        cursor_screen = QGuiApplication.screenAt(QCursor.pos())
        focus = None
        for screen in QGuiApplication.screens():
            if screen.geometry().isEmpty():
                continue
            image = screen.grabWindow(0)
            if image.isNull():
                continue
            overlay = Selection(screen, image)
            overlay.selected.connect(self._selected)
            overlay.cancelled.connect(self.cancel)
            self.overlays.append(overlay)
            if screen == cursor_screen:
                focus = overlay
        if not self.overlays:
            self._finish()
            QMessageBox.warning(None, "无法截屏", "当前屏幕没有返回图像。请检查截屏权限后重试。")
            return
        for overlay in self.overlays:
            overlay.show()
        focus = focus or self.overlays[0]
        focus.raise_()
        focus.activateWindow()
        focus.setFocus()

    def _selected(self, image):
        if self.pending_preview or not self.active or image.isNull():
            return
        self.pending_preview = True
        self._hide_overlays()
        QTimer.singleShot(0, lambda: self._show_preview(image))

    def _show_preview(self, image):
        self._finish()
        self.preview = CapturePreview(image)
        self.preview.saved.connect(self.saved)
        self.preview.finished.connect(self._preview_closed)
        self.preview.show()
        self.preview.activateWindow()

    def _preview_closed(self):
        self.preview = None

    def _screen_removed(self, _screen):
        if not self.pending_preview:
            self.cancel()

    def _hide_overlays(self):
        for window in self.overlays:
            window.hide()
            window.deleteLater()
        self.overlays.clear()

    def cancel(self):
        if self.active and not self.pending_preview:
            self._finish()

    def _finish(self):
        self._hide_overlays()
        self.active = self.pending_preview = False
        self.finished.emit()
