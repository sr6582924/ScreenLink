import ipaddress
import os
from pathlib import Path
import queue
import secrets
import sys
import time
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QGuiApplication, QKeySequence
from PySide6.QtWidgets import QApplication, QInputDialog, QLineEdit, QListWidgetItem, QMessageBox

from .brand import badge_icon
from .bridge import Bridge
from .capture import Capture
from .discovery import Discovery, random_name, valid_id
from .hotkeys import GlobalHotkey, HotkeyError
from .launcher import Launcher
from .permissions import PermissionDialog, PermissionRequired
from .settings import Settings
from .network import Connection, Password, ProtocolError, local_addresses
from .transfer import ClipboardTransfer


def cache_directory(platform):
    if platform == "win":
        return Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local")) / "ScreenLink" / "Received"
    return Path.home() / "Library" / "Application Support" / "ScreenLink" / "Received"


class App:
    def __init__(self, application, desktop_type):
        self.application = application
        badge = badge_icon()
        self.application.setWindowIcon(badge)
        self.settings = Settings(badge)
        self.capture = Capture(self.settings)
        self.launcher = Launcher(self.open_settings, self.capture.start, application.quit)
        self.desktop = desktop_type(int(self.launcher.winId()))
        self.permission_dialog = PermissionDialog(self.settings) if self.desktop.name == "mac" else None
        if self.permission_dialog is not None:
            self.settings.permissions.show()
            self.settings.permissions.clicked.connect(lambda: self._show_permissions())
            self.capture.permission_required.connect(self._show_permissions)
            application.applicationStateChanged.connect(self._refresh_permissions)
        self.events = queue.SimpleQueue()
        self.bridge = Bridge(self.desktop, lambda event, data: self.events.put((None, event, data)))
        self.connection = None
        self.transfer = None
        self.started = False
        self.clipboard_sequence = None
        self.file_sequence = None
        self.pending = None
        self.next_clipboard = 0
        self.listener = None
        self.retiring = set()
        self.closing = False
        self.restart_listener = False
        self.devices = {}
        self.direction = "right"
        self.cache = cache_directory(self.desktop.name)
        preferences = self.launcher.preferences
        self.identity = preferences.value("device/identity", "", type=str)
        if not valid_id(self.identity):
            self.identity = secrets.token_hex(16)
            preferences.setValue("device/identity", self.identity)
        self.device_name = preferences.value("device/name", "", type=str)
        if not self.device_name or len(self.device_name) > 32 or not self.device_name.isprintable():
            self.device_name = random_name()
            preferences.setValue("device/name", self.device_name)
        self.password = Password.from_setting(preferences.value("device/password", "", type=str))
        self._password_label()
        addresses = local_addresses()
        shown_addresses = [address for address in addresses if not address.startswith("127.")]
        local = ", ".join(shown_addresses) or "暂无局域网 IPv4 地址"
        self.settings.local_device.setText(f"本机  {self.device_name}  ·  {local}")
        self.settings.local_device.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.discovery = Discovery(identity=self.identity, name=self.device_name, platform=self.desktop.name,
                                   addresses=addresses, post=lambda kind, data: self.post(None, kind, data))
        self.settings.devices.itemSelectionChanged.connect(self._device_selection)
        self.settings.devices.itemDoubleClicked.connect(lambda _item: self._join_device())
        self.settings.connect_device.clicked.connect(self._join_device)
        self.settings.join.clicked.connect(self._join_ip)
        self.settings.ip.returnPressed.connect(self._join_ip)
        self.settings.password.clicked.connect(self._set_password)
        self.settings.verify.clicked.connect(self._confirm)
        self.settings.stop.clicked.connect(lambda: self.disconnect())
        self.capture.started.connect(self._capture_started)
        self.capture.finished.connect(self._capture_finished)
        self.capture.saved.connect(self._capture_saved)
        self.settings.capture_button.clicked.connect(self.capture.start)
        self.settings.save_shortcut.clicked.connect(self._save_shortcut)
        self.hotkey = None
        self._load_shortcut()
        for edge, button in self.settings.direction_buttons.items():
            button.clicked.connect(lambda _checked, edge=edge: self.change_direction(edge))
        self.settings.direction_buttons[self.direction].setChecked(True)
        self.timer = QTimer(self.launcher)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(8)
        self.application.aboutToQuit.connect(self.close)
        self.launcher.show()
        self.discovery.start()
        self._ensure_listener()

    def open_settings(self):
        if not self.settings.isVisible():
            self.settings.adjustSize()
            screen = QGuiApplication.screenAt(self.launcher.frameGeometry().center())
            area = (screen or QGuiApplication.primaryScreen()).availableGeometry()
            self.settings.move(area.center() - self.settings.rect().center())
        self.settings.showNormal()
        self.settings.raise_()
        self.settings.activateWindow()

    def _show_permissions(self, missing=()):
        if self.permission_dialog is not None:
            if not self.settings.isVisible():
                self.open_settings()
            self.permission_dialog.present(missing)

    def _refresh_permissions(self, state):
        if state == Qt.ApplicationState.ApplicationActive and self.permission_dialog.isVisible():
            self.permission_dialog.refresh()

    def _load_shortcut(self):
        default = "Ctrl+Alt+4" if sys.platform == "darwin" else "Ctrl+Shift+4"
        value = self.capture.preferences.value("capture/shortcut", default, type=str)
        sequence = QKeySequence.fromString(value, QKeySequence.SequenceFormat.PortableText)
        self.settings.capture_shortcut.setKeySequence(sequence)
        self._apply_shortcut(sequence)

    def _apply_shortcut(self, sequence):
        try:
            if self.hotkey is None:
                self.hotkey = GlobalHotkey(self.application, self.capture.start)
            self.hotkey.configure(sequence)
        except HotkeyError as error:
            self.settings.capture_status.setText(str(error))
            return False
        self.settings.capture_status.setText("快捷键已停用。" if sequence.isEmpty() else "全局快捷键已启用。")
        return True

    def _save_shortcut(self):
        sequence = self.settings.capture_shortcut.keySequence()
        if self._apply_shortcut(sequence):
            self.capture.preferences.setValue("capture/shortcut", sequence.toString(QKeySequence.SequenceFormat.PortableText))
        else:
            default = "Ctrl+Alt+4" if sys.platform == "darwin" else "Ctrl+Shift+4"
            active = self.capture.preferences.value("capture/shortcut", default, type=str)
            self.settings.capture_shortcut.setKeySequence(QKeySequence.fromString(active, QKeySequence.SequenceFormat.PortableText))

    def _capture_started(self):
        self.settings_was_visible = self.settings.isVisible()
        self.bridge.set_suspended(True)
        self.settings.hide()
        self.launcher.hide()

    def _capture_finished(self):
        self.launcher.show()
        if self.settings_was_visible:
            self.settings.show()
        self.bridge.set_suspended(False)

    def _capture_saved(self, path):
        self.settings.capture_status.setText(f"已保存 {Path(path).name}")

    def post(self, connection, event, data):
        self.events.put((connection, event, data))

    def _new_connection(self, host, expected=None):
        return Connection(host=host, platform=self.desktop.name, name=self.device_name, identity=self.identity,
                          post=self.post, password=self.password if host else None, expected=expected)

    def _ensure_listener(self):
        if self.closing or self.connection is not None or self.listener is not None or self.retiring:
            return
        self.listener = self._new_connection(True)
        self.listener.start("0.0.0.0")

    def _retire(self, connection):
        self.retiring.add(connection)
        connection.stop()

    def _device_selection(self):
        self.settings.connect_device.setEnabled(self.connection is None and self.settings.devices.currentItem() is not None)

    def _update_devices(self):
        widget = self.settings.devices
        old = widget.currentItem()
        selected = old.data(Qt.ItemDataRole.UserRole) if old else None
        widget.clear()
        for device in sorted(self.devices.values(), key=lambda value: (value.name, value.address)):
            system = "Windows" if device.platform == "win" else "Mac"
            item = QListWidgetItem(f"{device.name}  ·  {system}  ·  {device.address}")
            item.setData(Qt.ItemDataRole.UserRole, device.identifier)
            widget.addItem(item)
            if device.identifier == selected:
                widget.setCurrentItem(item)
        self.settings.discovery_status.setText(f"找到 {len(self.devices)} 台设备" if self.devices
                                               else "正在查找同一局域网的设备…")
        self._device_selection()

    def _join_device(self):
        item = self.settings.devices.currentItem()
        if item is None:
            return
        device = self.devices.get(item.data(Qt.ItemDataRole.UserRole))
        if device is not None:
            self._join(device.address, device.identifier, device.name)

    def _join_ip(self):
        try:
            address = ipaddress.IPv4Address(self.settings.ip.text().strip())
            if address.is_unspecified or address.is_multicast or int(address) == 0xFFFFFFFF:
                raise ValueError
        except ValueError:
            self.settings.status.setText("请输入有效的对方 IPv4 地址，如 192.168.1.20")
            return
        self._join(str(address), None, str(address))

    def _join(self, address, expected, label):
        if self.connection is not None:
            return
        self.connection = self._new_connection(False, expected)
        self.connection.start(address)
        self._set_busy(True)
        self.settings.status.setText(f"正在连接 {label}…")

    def _set_busy(self, busy):
        for widget in (self.settings.join, self.settings.ip, self.settings.password):
            widget.setEnabled(not busy)
        self.settings.stop.setEnabled(busy)
        self._device_selection()

    def _password_label(self):
        self.settings.password.setText("更改本机连接密码" if self.password else "设置本机连接密码")

    def _set_password(self):
        prompt = "新密码需要 8–128 个字符。留空并确认可关闭密码。"
        password, accepted = QInputDialog.getText(self.settings, "本机连接密码", prompt, QLineEdit.EchoMode.Password)
        if not accepted or self.connection is not None:
            return
        if password and not 8 <= len(password) <= 128:
            self.settings.status.setText("连接密码需要 8–128 个字符")
            return
        if not password and self.password is not None:
            choice = QMessageBox.question(self.settings, "关闭连接密码", "确定关闭本机的连接密码？")
            if choice != QMessageBox.StandardButton.Yes or self.connection is not None:
                return
        self.password = Password.create(password) if password else None
        self.launcher.preferences.setValue("device/password", self.password.setting() if self.password else "")
        self._password_label()
        self.settings.status.setText("已更新本机连接密码" if password else "本机连接密码已关闭")
        if self.listener is not None:
            self.restart_listener = True
            self.listener.stop()
        else:
            self._ensure_listener()

    def _confirm(self):
        connection = self.connection
        if connection is None or connection.stopped.is_set():
            return
        if not self.started:
            try:
                self.desktop.start(self.bridge)
            except PermissionRequired as error:
                self.settings.status.setText(f"请先开启{error}，再确认连接")
                self._show_permissions(error.missing)
                return
            except (OSError, RuntimeError) as error:
                QMessageBox.critical(self.settings, "无法使用键鼠共享", str(error))
                if self.connection is connection:
                    self.disconnect()
                return
            self.started = True
        if self.connection is connection:
            connection.confirm()
            self.settings.verify.setEnabled(False)
            self.settings.status.setText("本机已确认，等待对方确认或验证密码…")

    def disconnect(self, note="已断开", *, network_closed=False):
        if self.connection is not None:
            connection, self.connection = self.connection, None
            if not network_closed:
                self._retire(connection)
        self.bridge.disconnect()
        self.transfer = None
        self.file_sequence = None
        self._discard_pending()
        self.settings.status.setText(note)
        self.settings.focus.setText("键鼠在本机")
        self.settings.clipboard_status.setText("配对后共享文本和文件")
        self.settings.verification.hide()
        self.settings.verify.hide()
        self._set_busy(False)
        self.launcher.set_connected(False)
        self._ensure_listener()

    def change_direction(self, edge):
        self.direction = edge
        self.bridge.set_edge(edge)

    def _discard_pending(self):
        if self.pending is not None:
            item = self.pending[0]
            item.discard()
            if item.kind == "files":
                self.launcher.finish_file_transfer("receive", item.transfer_id, "未就绪")
            self.pending = None

    def _event(self, connection, kind, data):
        if connection in self.retiring:
            if kind == "closed":
                self.retiring.discard(connection)
                self._ensure_listener()
            elif kind == "clipboard-item":
                data.discard()
            return
        if connection is not None and connection is self.listener:
            if kind == "closed":
                self.listener = None
                if self.restart_listener:
                    self.restart_listener = False
                    self._ensure_listener()
                elif self.connection is None and not self.closing:
                    self.settings.discovery_status.setText(f"无法接收入站连接：{data}")
                return
            if kind != "verify" or connection.stopped.is_set():
                return
            if self.connection is not None:
                current = self.connection
                simultaneous = (not current.host and self.transfer is None
                                and current.expected in (None, connection.peer_identity)
                                and self.identity > connection.peer_identity)
                if not simultaneous:
                    self.listener = None
                    self._retire(connection)
                    return
                self._retire(current)
            self.listener = None
            self.connection = connection
            self._set_busy(True)
        if connection is not None and connection is not self.connection:
            if kind == "clipboard-item":
                data.discard()
            return
        if kind == "device-seen":
            self.devices[data.identifier] = data
            self._update_devices()
        elif kind == "device-left":
            self.devices.pop(data, None)
            self._update_devices()
        elif kind == "discovery-error":
            self.settings.discovery_status.setText(f"自动发现不可用，可通过 IP 连接。{data}")
        elif kind == "verify":
            self.settings.status.setText(f"{connection.peer_name} 请求连接" if connection.host
                                         else f"正在连接 {connection.peer_name}")
            self.settings.verification.setText(f"核对两端校验值一致后确认\n{data}")
            self.settings.verification.show()
            self.settings.verify.show()
            self.settings.verify.setEnabled(True)
            if not self.capture.active:
                self.open_settings()
        elif kind == "password-required":
            password, accepted = QInputDialog.getText(self.settings, "连接密码", f"请输入 {connection.peer_name} 的连接密码",
                                                      QLineEdit.EchoMode.Password)
            if self.connection is connection:
                if accepted:
                    connection.provide_password(password)
                else:
                    self.disconnect("已取消连接")
        elif kind == "connected":
            if self.listener is not None:
                self._retire(self.listener)
                self.listener = None
            self.settings.verification.hide()
            self.settings.verify.hide()
            self.launcher.set_connected(True)
            system = "Windows" if connection.peer == "win" else "Mac"
            self.settings.status.setText(f"已连接 {connection.peer_name}（{system}）· 移到设定边缘可切屏")
            self.clipboard_sequence = self.desktop.sequence()
            self.bridge.connect(connection, self.direction)
            self.transfer = ClipboardTransfer(connection, self.cache)
            self.transfer.start()
            self.settings.clipboard_status.setText("剪贴板已连接 · 文件提示就绪后可粘贴")
        elif kind == "closed":
            self.disconnect(data, network_closed=True)
        elif kind == "control":
            try:
                self.bridge.handle(data)
            except (ProtocolError, OverflowError):
                self.disconnect("收到不兼容的控制消息，连接已关闭")
        elif kind == "layout":
            self.direction = data
            self.settings.direction_buttons[data].setChecked(True)
        elif kind == "focus":
            self.settings.focus.setText(data)
        elif kind == "park":
            self.bridge.park(data)
            if data == self.bridge.driving:
                self.settings.focus.setText("正在控制对方电脑 · F12 返回本机")
        elif kind == "cancel-input":
            self.bridge.cancel()
        elif kind == "clipboard-status":
            self.settings.clipboard_status.setText(data)
        elif kind == "file-progress":
            if self.transfer is not None and not self.transfer.failed.is_set():
                self.launcher.show_file_progress(data)
                direction = "发送" if data.direction == "send" else "接收"
                self.settings.clipboard_status.setText(f"正在{direction}文件 · {data.percent}%")
        elif kind == "file-sent":
            self.launcher.finish_file_transfer("send", data, "已发送")
        elif kind == "file-transfer-aborted":
            self.launcher.abort_file_transfers()
        elif kind == "clipboard-start":
            self.file_sequence = self.desktop.sequence()
            self.settings.clipboard_status.setText("正在接收文件…")
        elif kind == "clipboard-item":
            self._discard_pending()
            baseline = self.file_sequence if data.kind == "files" else self.desktop.sequence()
            self.pending = data, baseline, time.monotonic() + 2

    def _clipboard(self, now):
        current = self.desktop.sequence()
        if current != self.clipboard_sequence:
            try:
                item = self.desktop.read_clipboard()
            except BlockingIOError:
                return
            except (OSError, ValueError) as error:
                self.settings.clipboard_status.setText(str(error))
                item = None
            if self.desktop.sequence() != current:
                return
            self.clipboard_sequence = current
            if item is not None:
                self.transfer.offer(item)
        if self.pending is not None:
            item, baseline, deadline = self.pending
            try:
                written = self.desktop.write_clipboard(item, expected=baseline)
            except BlockingIOError:
                if now >= deadline:
                    self._discard_pending()
                    self.settings.clipboard_status.setText("剪贴板正忙，请在对方重新复制")
                return
            except OSError as error:
                self._discard_pending()
                self.settings.clipboard_status.setText(f"写入剪贴板失败。{error}")
                return
            if written is None:
                self._discard_pending()
                self.settings.clipboard_status.setText("本机剪贴板有新内容，请在对方重新复制")
            else:
                self.pending = None
                self.clipboard_sequence = written
                if item.kind == "files":
                    self.launcher.finish_file_transfer("receive", item.transfer_id, "可粘贴")
                self.settings.clipboard_status.setText(f"{len(item.value)} 个文件已就绪，可以粘贴" if item.kind == "files"
                                          else "文本已就绪，可以粘贴")

    def tick(self):
        for _ in range(256):
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            self._event(*event)
        now = time.monotonic()
        if self.transfer is not None and now >= self.next_clipboard:
            self.next_clipboard = now + 0.05
            self._clipboard(now)

    def close(self):
        self.closing = True
        self.timer.stop()
        self.discovery.stop()
        workers = self.retiring | {worker for worker in (self.listener, self.connection) if worker is not None}
        for worker in workers:
            worker.stop()
        if self.hotkey is not None:
            self.hotkey.close()
        self.disconnect()
        self.desktop.stop()
        deadline = time.monotonic() + 1
        for worker in workers:
            worker.wait(max(0, deadline - time.monotonic()))


def main():
    if sys.platform == "win32":
        from .windows import Desktop, prepare_gui
        prepare_gui()
    elif sys.platform == "darwin":
        from .macos import Desktop
    else:
        raise SystemExit("ScreenLink 需要 Windows 或 macOS。")
    application = QApplication(sys.argv)
    application.setApplicationName("ScreenLink")
    application.setOrganizationName("ScreenLink")
    application.setQuitOnLastWindowClosed(False)
    app = App(application, Desktop)
    if sys.platform == "darwin":
        application.applicationStateChanged.connect(
            lambda state: app.launcher.restore_visibility() if state == Qt.ApplicationState.ApplicationActive else None
        )
    return application.exec()
