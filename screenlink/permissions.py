from dataclasses import dataclass
from pathlib import Path
import sys

from PySide6.QtCore import QOperatingSystemVersion, Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QDialog, QGridLayout, QLabel, QPushButton


@dataclass(frozen=True)
class Permission:
    label: str
    anchor: str
    preflight: str
    request: str

    def granted(self):
        import Quartz

        check = getattr(Quartz, self.preflight, None)
        return bool(check()) if check is not None else None

    def open_settings(self):
        import Quartz

        # Requesting first registers the running app with the corresponding list.
        request = getattr(Quartz, self.request, None)
        if request is not None and not self.granted():
            request()
        version = QOperatingSystemVersion.current().majorVersion()
        pane = ("com.apple.settings.PrivacySecurity.extension" if version >= 13
                else "com.apple.preference.security")
        base = f"x-apple.systempreferences:{pane}"
        return (QDesktopServices.openUrl(QUrl(f"{base}?{self.anchor}"))
                or QDesktopServices.openUrl(QUrl(f"{base}?Privacy")))


INPUT_MONITORING = Permission("输入监控", "Privacy_ListenEvent",
                             "CGPreflightListenEventAccess", "CGRequestListenEventAccess")
ACCESSIBILITY = Permission("辅助功能", "Privacy_Accessibility",
                           "CGPreflightPostEventAccess", "CGRequestPostEventAccess")
SCREEN_CAPTURE = Permission("屏幕录制", "Privacy_ScreenCapture",
                            "CGPreflightScreenCaptureAccess", "CGRequestScreenCaptureAccess")
KEYBOARD_PERMISSIONS = (INPUT_MONITORING, ACCESSIBILITY)
MAC_PERMISSIONS = (*KEYBOARD_PERMISSIONS, SCREEN_CAPTURE)


class PermissionRequired(RuntimeError):
    def __init__(self, missing):
        self.missing = tuple(missing)
        super().__init__("、".join(permission.label for permission in self.missing))


class PermissionDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("ScreenLink 权限检测")
        self.setMinimumWidth(400)
        grid = QGridLayout(self)
        grid.setContentsMargins(18, 16, 18, 16)
        grid.setHorizontalSpacing(16)
        grid.setVerticalSpacing(8)
        grid.setColumnStretch(0, 1)

        executable = Path(sys.executable)
        bundle = next((parent for parent in executable.parents if parent.suffix == ".app"), None)
        if getattr(sys, "frozen", False) and bundle is not None:
            target = QLabel(f"授权对象  {bundle.name}", self)
            target.setToolTip(str(bundle))
        else:
            target = QLabel("从源码启动时，请选择系统弹窗中显示的 App。", self)
        target.setTextFormat(Qt.TextFormat.PlainText)
        target.setWordWrap(True)
        grid.addWidget(target, 0, 0, 1, 3)

        self.rows = {}
        for row, permission in enumerate(MAC_PERMISSIONS, start=1):
            label = QLabel(permission.label, self)
            status = QLabel(self)
            button = QPushButton("打开", self)
            button.setAccessibleName(f"打开{permission.label}设置")
            button.setToolTip(f"打开系统设置中的{permission.label}")
            button.setAutoDefault(False)
            button.clicked.connect(lambda _checked, item=permission: self._open(item))
            grid.addWidget(label, row, 0)
            grid.addWidget(status, row, 1)
            grid.addWidget(button, row, 2)
            self.rows[permission] = (status, button)

        self.notice = QLabel(self)
        self.notice.setWordWrap(True)
        grid.addWidget(self.notice, 4, 0, 1, 3)
        refresh = QPushButton("重新检测", self)
        refresh.setAutoDefault(False)
        refresh.clicked.connect(self.refresh)
        grid.addWidget(refresh, 5, 0, 1, 3, Qt.AlignmentFlag.AlignRight)

    def present(self, missing=()):
        self.refresh()
        if missing:
            self.notice.setText(f"需要开启{'、'.join(permission.label for permission in missing)}。授权后返回这里重新检测。")
        self.show()
        self.raise_()
        self.activateWindow()
        if missing and not self.rows[missing[0]][1].isHidden():
            self.rows[missing[0]][1].setFocus()

    def refresh(self):
        states = [permission.granted() for permission in self.rows]
        for (status, button), granted in zip(self.rows.values(), states):
            text = "已授权" if granted else "未检测到授权" if granted is False else "无法检测"
            status.setText(text)
            button.setVisible(granted is not True)
        if all(states):
            self.notice.setText("三项权限均已授权。")
        else:
            self.notice.setText("如果系统设置已开启但这里仍显示未授权，请退出并重新打开 ScreenLink。")

    def _open(self, permission):
        if permission.open_settings():
            self.notice.setText(f"在系统设置的「{permission.label}」中授权，再返回重新检测。")
        else:
            self.notice.setText(f"请手动打开系统设置 → 隐私与安全 → {permission.label}。")
