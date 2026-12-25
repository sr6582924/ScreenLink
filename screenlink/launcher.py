from PySide6.QtCore import QPoint, QRectF, QSettings, QTimer, Qt
from PySide6.QtGui import QColor, QGuiApplication, QPainter, QPen
from PySide6.QtWidgets import QApplication, QMenu, QWidget

from .brand import paint_badge


IDLE_TOOLTIP = "ScreenLink · 点击设置，按住拖动"
FILE_DIRECTIONS = {"send": ("↑", "发送", "#86c6ff"), "receive": ("↓", "接收", "#78e6b8")}


class Launcher(QWidget):
    """An always-on-top entry point for the settings window."""

    def __init__(self, open_settings, take_screenshot, quit_app):
        super().__init__(None, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint
                         | Qt.WindowType.WindowStaysOnTopHint)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_MacAlwaysShowToolWindow)
        self.setFixedSize(56, 56)
        self.setAccessibleName("打开 ScreenLink 设置")
        self.setToolTip(IDLE_TOOLTIP)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.open_settings = open_settings
        self.take_screenshot = take_screenshot
        self.quit_app = quit_app
        self.preferences = QSettings()
        self.press_position = None
        self.connected = False
        self.dragging = False
        self.file_progress = {}
        self.file_notice = ""
        self.file_notice_timer = QTimer(self)
        self.file_notice_timer.setSingleShot(True)
        self.file_notice_timer.timeout.connect(self._clear_file_notice)

        area = QGuiApplication.primaryScreen().availableGeometry()
        fallback = QPoint(area.right() - self.width() - 20, area.top() + area.height() // 3)
        saved = self.preferences.value("launcher/position", fallback)
        self.move(self._visible_position(saved if isinstance(saved, QPoint) else fallback))
        QGuiApplication.instance().screenRemoved.connect(self.restore_visibility)

    def _visible_position(self, position):
        screen = QGuiApplication.screenAt(position + self.rect().center()) or QGuiApplication.primaryScreen()
        area = screen.availableGeometry()
        return QPoint(min(max(position.x(), area.left()), max(area.left(), area.right() - self.width() + 1)),
                      min(max(position.y(), area.top()), max(area.top(), area.bottom() - self.height() + 1)))

    def restore_visibility(self, *_args):
        self.move(self._visible_position(self.pos()))

    def set_connected(self, connected):
        self.connected = connected
        if not connected:
            self.file_progress.clear()
            self._clear_file_notice()
        else:
            self.update()

    def show_file_progress(self, progress):
        self.file_progress[progress.direction] = progress
        self._update_transfer_display()

    def finish_file_transfer(self, direction, transfer_id, notice):
        progress = self.file_progress.get(direction)
        if progress is not None and progress.transfer_id == transfer_id:
            del self.file_progress[direction]
            self._show_file_notice(notice)

    def abort_file_transfers(self):
        if self.file_progress:
            self.file_progress.clear()
            self._show_file_notice("传输失败")

    def _show_file_notice(self, notice):
        self.file_notice = notice
        self.file_notice_timer.start(3500)
        self._update_transfer_display()

    def _clear_file_notice(self):
        self.file_notice = ""
        self.file_notice_timer.stop()
        self._update_transfer_display()

    def _update_transfer_display(self):
        descriptions = [f"正在{FILE_DIRECTIONS[direction][1]}文件 {progress.percent}%"
                        for direction, progress in self.file_progress.items()]
        status = " · ".join(descriptions) or self.file_notice
        self.setToolTip(f"ScreenLink · {status}" if status else IDLE_TOOLTIP)
        self.setAccessibleDescription(status)
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        if not self.file_progress and not self.file_notice:
            paint_badge(painter, QRectF(self.rect()), self.connected)
            return
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#17323e"))
        painter.drawEllipse(QRectF(3, 2, 50, 50))
        font = painter.font()
        font.setPixelSize(11)
        font.setBold(True)
        painter.setFont(font)
        if not self.file_progress:
            color = "#ffb9a9" if self.file_notice in ("传输失败", "未就绪") else "#78e6b8"
            painter.setPen(QColor(color))
            painter.drawText(QRectF(3, 2, 50, 50), Qt.AlignmentFlag.AlignCenter, self.file_notice)
            return
        for index, (direction, progress) in enumerate(sorted(self.file_progress.items(), reverse=True)):
            arrow, _, color = FILE_DIRECTIONS[direction]
            inset = 5 + index * 4
            arc = QRectF(inset, inset - 1, 56 - 2 * inset, 56 - 2 * inset)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#405662"), 2.5))
            painter.drawEllipse(arc)
            pen = QPen(QColor(color), 2.5)
            pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(pen)
            if progress.percent:
                painter.drawArc(arc, 90 * 16, -(360 * 16 * progress.percent // 100))
            row = 20 if len(self.file_progress) == 1 else 14 + index * 12
            painter.drawText(QRectF(5, row, 46, 14), Qt.AlignmentFlag.AlignCenter, f"{arrow}{progress.percent}%")

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.press_position = event.globalPosition().toPoint()
            self.press_origin = self.pos()
            self.dragging = False
            event.accept()

    def mouseMoveEvent(self, event):
        if self.press_position is None:
            return
        displacement = event.globalPosition().toPoint() - self.press_position
        if self.dragging or displacement.manhattanLength() >= QApplication.startDragDistance():
            self.dragging = True
            self.move(self.press_origin + displacement)

    def mouseReleaseEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self.press_position is None:
            return
        self.press_position = None
        if self.dragging:
            self.restore_visibility()
            self.preferences.setValue("launcher/position", self.pos())
        elif self.rect().contains(event.position().toPoint()):
            self.open_settings()
        event.accept()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.open_settings()
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        menu = QMenu(self)
        menu.addAction("打开设置", self.open_settings)
        menu.addAction("框选截屏", self.take_screenshot)
        menu.addSeparator()
        menu.addAction("退出 ScreenLink", self.quit_app)
        menu.exec(event.globalPos())
