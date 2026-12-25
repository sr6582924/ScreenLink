from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QButtonGroup, QFrame, QGridLayout, QHBoxLayout, QKeySequenceEdit,
                               QLabel, QLineEdit, QListWidget, QPushButton, QVBoxLayout, QWidget)


STYLE = """
QWidget#settings { background: #f0f5f3; color: #17323e; }
QLabel { color: #17323e; }
QLabel#title { font-size: 28px; font-weight: 700; }
QLabel#status, QLabel#detail { color: #45616b; }
QLabel#section { font-size: 15px; font-weight: 700; }
QFrame#card { background: white; border: 1px solid #dce8e4; border-radius: 12px; }
QPushButton, QLineEdit, QKeySequenceEdit, QListWidget {
    color: #17323e; background: #f6faf8; border: 1px solid #d8e5e0;
    border-radius: 7px; padding: 6px 9px; min-height: 19px;
}
QPushButton { font-weight: 600; }
QPushButton:hover { background: #e6f3ed; }
QPushButton:focus, QComboBox:focus, QLineEdit:focus { border-color: #278369; }
QPushButton#primary, QPushButton:checked { background: #17323e; color: white; border-color: #17323e; }
QPushButton#primary:hover, QPushButton:checked:hover { background: #254956; }
QPushButton:disabled, QComboBox:disabled, QLineEdit:disabled { color: #718289; background: #edf2f0; }
QListWidget::item { padding: 5px; }
QListWidget::item:selected { color: #17323e; background: #ccebdc; }
"""


def label(text, role=None):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    if role:
        widget.setObjectName(role)
    return widget


class Settings(QWidget):
    def __init__(self, badge):
        super().__init__()
        self.setObjectName("settings")
        self.setWindowTitle("ScreenLink 设置")
        self.setWindowIcon(badge)
        self.setMinimumWidth(456)
        self.setStyleSheet(STYLE)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(11)
        header = QHBoxLayout()
        header.addWidget(label("ScreenLink", "title"), 1)
        self.permissions = QPushButton("权限检测", self)
        self.permissions.hide()
        header.addWidget(self.permissions)
        layout.addLayout(header)
        self.status = label("尚未连接", "status")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)

        pairing, pair_grid = self._card(layout, "局域网设备")
        pair_grid.setColumnStretch(0, 1)
        self.local_device = label("", "detail")
        self.local_device.setWordWrap(True)
        self.devices = QListWidget(pairing)
        self.devices.setAccessibleName("可连接的设备")
        self.devices.setFixedHeight(96)
        self.discovery_status = label("正在查找同一局域网的设备…", "detail")
        self.discovery_status.setWordWrap(True)
        self.connect_device = QPushButton("连接选中设备", pairing)
        self.connect_device.setObjectName("primary")
        self.connect_device.setEnabled(False)
        self.ip = QLineEdit(pairing)
        self.ip.setPlaceholderText("对方的 IP 地址")
        self.ip.setAccessibleName("对方的 IPv4 地址")
        self.join = QPushButton("通过 IP 连接", pairing)
        self.password = QPushButton("设置本机连接密码", pairing)
        self.stop = QPushButton("断开", pairing)
        self.verification = label("", "detail")
        self.verification.setWordWrap(True)
        self.verify = QPushButton("一致，允许连接", pairing)
        self.verify.setObjectName("primary")
        self.verification.hide()
        self.verify.hide()
        pair_grid.addWidget(self.local_device, 1, 0, 1, 3)
        pair_grid.addWidget(self.devices, 2, 0, 1, 3)
        pair_grid.addWidget(self.discovery_status, 3, 0, 1, 2)
        pair_grid.addWidget(self.connect_device, 3, 2)
        pair_grid.addWidget(self.ip, 4, 0, 1, 2)
        pair_grid.addWidget(self.join, 4, 2)
        pair_grid.addWidget(self.password, 5, 0, 1, 2, Qt.AlignmentFlag.AlignLeft)
        pair_grid.addWidget(self.stop, 5, 2)
        pair_grid.addWidget(self.verification, 6, 0, 1, 2)
        pair_grid.addWidget(self.verify, 6, 2)
        self.stop.setEnabled(False)

        screen, grid = self._card(layout, "对方屏幕位置")
        self.directions = QButtonGroup(self)
        self.direction_buttons = {}
        for text, value, row, column in (("↑ 上", "up", 1, 1), ("← 左", "left", 2, 0),
                                          ("右 →", "right", 2, 2), ("↓ 下", "down", 3, 1)):
            button = QPushButton(text, screen)
            button.setCheckable(True)
            self.directions.addButton(button)
            self.direction_buttons[value] = button
            grid.addWidget(button, row, column)
        local = label("本机主屏幕", "detail")
        local.setAlignment(Qt.AlignmentFlag.AlignCenter)
        grid.addWidget(local, 2, 1)
        for column in range(3):
            grid.setColumnStretch(column, 1)

        capture, capture_grid = self._card(layout, "截屏")
        capture_grid.setColumnStretch(0, 1)
        self.capture_button = QPushButton("框选截屏", capture)
        capture_grid.addWidget(self.capture_button, 0, 3)
        self.capture_shortcut = QKeySequenceEdit(capture)
        self.capture_shortcut.setAccessibleName("截屏快捷键")
        self.capture_shortcut.setMaximumSequenceLength(1)
        self.capture_shortcut.setClearButtonEnabled(True)
        self.save_shortcut = QPushButton("应用", capture)
        capture_grid.addWidget(label("全局快捷键", "detail"), 1, 0)
        capture_grid.addWidget(self.capture_shortcut, 1, 1, 1, 2)
        capture_grid.addWidget(self.save_shortcut, 1, 3)
        self.capture_status = label("", "detail")
        self.capture_status.setWordWrap(True)
        capture_grid.addWidget(self.capture_status, 2, 0, 1, 4)

        self.focus = label("键鼠在本机", "detail")
        self.clipboard_status = label("配对后共享文本和文件", "detail")
        for widget in (self.focus, self.clipboard_status):
            widget.setWordWrap(True)
            layout.addWidget(widget)

    @staticmethod
    def _card(layout, title):
        card = QFrame()
        card.setObjectName("card")
        grid = QGridLayout(card)
        grid.setContentsMargins(13, 11, 13, 12)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        grid.addWidget(label(title, "section"), 0, 0, 1, 3)
        layout.addWidget(card)
        return card, grid
