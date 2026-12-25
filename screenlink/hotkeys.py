import ctypes as C
import sys

from PySide6.QtCore import QAbstractNativeEventFilter, QTimer, Qt

from .keys import SCAN_TO_MAC


Modifier = Qt.KeyboardModifier
KEY = Qt.Key
PC_LETTERS = dict(zip("QWERTYUIOPASDFGHJKLZXCVBNM", (
    *range(0x10, 0x1A), *range(0x1E, 0x27), *range(0x2C, 0x33),
)))
PC_KEYS = PC_LETTERS | dict(zip("1234567890", range(2, 12))) | {" ": 0x39}
PC_FUNCTIONS = (*range(0x3B, 0x45), 0x57)
WIN_MODIFIERS = {Modifier.AltModifier: 1, Modifier.ControlModifier: 2,
                 Modifier.ShiftModifier: 4, Modifier.MetaModifier: 8}
MAC_MODIFIERS = {Modifier.ControlModifier: 1 << 8, Modifier.ShiftModifier: 1 << 9,
                 Modifier.AltModifier: 1 << 11, Modifier.MetaModifier: 1 << 12}


class HotkeyError(ValueError):
    pass


def native_combination(sequence, platform):
    if sequence.isEmpty():
        return None
    if sequence.count() != 1:
        raise HotkeyError("截屏快捷键只能设置一组组合键。")
    combination = sequence[0]
    modifiers, key = combination.keyboardModifiers(), combination.key().value
    mapping = MAC_MODIFIERS if platform == "darwin" else WIN_MODIFIERS
    mask = Modifier.NoModifier
    for modifier in mapping:
        mask |= modifier
    flags = sum(value for modifier, value in mapping.items() if modifiers & modifier)
    if (modifiers & mask) != modifiers or flags in (0, mapping[Modifier.ShiftModifier]):
        raise HotkeyError("请至少按住 Ctrl、Alt、Command 或 Win 中的一个修饰键。")
    if KEY.Key_F1.value <= key <= KEY.Key_F11.value:
        offset = key - KEY.Key_F1.value
        code = SCAN_TO_MAC[PC_FUNCTIONS[offset]] if platform == "darwin" else 0x70 + offset
    elif 0 <= key <= 0x7F and chr(key) in PC_KEYS:
        code = SCAN_TO_MAC[PC_KEYS[chr(key)]] if platform == "darwin" else key
    else:
        raise HotkeyError("请选择字母、数字、空格或 F1–F11 作为主键。")
    return code, flags


class WindowsHotkeys(QAbstractNativeEventFilter):
    def __init__(self, app, callback):
        super().__init__()
        from ctypes import wintypes as W

        from .windows import signature, user

        self.app = app
        self.callback = callback
        self.message = W.MSG
        self.add = signature(user, "RegisterHotKey", W.BOOL, W.HWND, C.c_int, W.UINT, W.UINT)
        self.remove = signature(user, "UnregisterHotKey", W.BOOL, W.HWND, C.c_int)
        self.current = None
        app.installNativeEventFilter(self)

    def register(self, identifier, key, modifiers):
        if not self.add(None, identifier, modifiers | 0x4000, key):
            raise HotkeyError("系统无法注册该组合键，可能已被占用。请换一个组合键。")
        self.current = identifier
        return identifier

    def unregister(self, identifier):
        self.remove(None, identifier)
        if self.current == identifier:
            self.current = None

    def nativeEventFilter(self, event_type, address):
        if self.current is not None and bytes(event_type).startswith(b"windows_") and int(address):
            message = self.message.from_address(int(address))
            if message.message == 0x0312 and message.wParam == self.current:
                QTimer.singleShot(0, self.callback)
                return True, 0
        return False, 0

    def close(self):
        self.app.removeNativeEventFilter(self)


def fourcc(tag):
    return int.from_bytes(tag, "big")


class CarbonIdentifier(C.Structure):
    _fields_ = [("signature", C.c_uint32), ("id", C.c_uint32)]


class CarbonEventType(C.Structure):
    _fields_ = [("event_class", C.c_uint32), ("event_kind", C.c_uint32)]


class MacHotkeys:
    def __init__(self, _app, callback):
        try:
            carbon = C.CDLL("/System/Library/Frameworks/Carbon.framework/Carbon")
        except OSError as error:
            raise HotkeyError("无法启动 macOS 全局快捷键。") from error
        self.callback = callback
        self.current = None
        pointer, uint = C.c_void_p, C.c_uint32
        handler = C.CFUNCTYPE(C.c_int32, pointer, pointer, pointer)

        def bind(name, result, *parameters):
            function = getattr(carbon, name)
            function.restype = result
            function.argtypes = parameters
            return function

        self.target = bind("GetApplicationEventTarget", pointer)()
        install = bind("InstallEventHandler", C.c_int32, pointer, handler, uint,
                       C.POINTER(CarbonEventType), pointer, C.POINTER(pointer))
        self.remove_handler = bind("RemoveEventHandler", C.c_int32, pointer)
        self.add = bind("RegisterEventHotKey", C.c_int32, uint, uint, CarbonIdentifier,
                        pointer, uint, C.POINTER(pointer))
        self.remove = bind("UnregisterEventHotKey", C.c_int32, pointer)
        self.read_parameter = bind("GetEventParameter", C.c_int32, pointer, uint, uint,
                                   pointer, C.c_size_t, pointer, pointer)
        self.handler = handler(self._dispatch)
        self.handler_ref = pointer()
        event = CarbonEventType(fourcc(b"keyb"), 6)
        if install(self.target, self.handler, 1, C.byref(event), None, C.byref(self.handler_ref)):
            raise HotkeyError("无法启动 macOS 全局快捷键。")

    def _dispatch(self, _next, event, _context):
        identifier = CarbonIdentifier()
        status = self.read_parameter(event, fourcc(b"----"), fourcc(b"hkid"), None,
                                     C.sizeof(identifier), None, C.byref(identifier))
        if status or identifier.signature != fourcc(b"SLHK") or identifier.id != self.current:
            return -9874  # eventNotHandledErr
        QTimer.singleShot(0, self.callback)
        return 0

    def register(self, identifier, key, modifiers):
        reference = C.c_void_p()
        status = self.add(key, modifiers, CarbonIdentifier(fourcc(b"SLHK"), identifier),
                          self.target, 0, C.byref(reference))
        if status:
            raise HotkeyError("系统无法注册该组合键，可能已被占用。请换一个组合键。")
        self.current = identifier
        return identifier, reference

    def unregister(self, token):
        identifier, reference = token
        self.remove(reference)
        if self.current == identifier:
            self.current = None

    def close(self):
        self.remove_handler(self.handler_ref)


class GlobalHotkey:
    def __init__(self, app, callback):
        backend = MacHotkeys if sys.platform == "darwin" else WindowsHotkeys
        self.backend = backend(app, callback)
        self.token = None
        self.identifier = 0x5130
        self.combination = None

    def configure(self, sequence):
        combination = native_combination(sequence, sys.platform)
        if combination == self.combination:
            return
        token = None
        if combination is not None:
            identifier = 0x5131 if self.identifier == 0x5130 else 0x5130
            token = self.backend.register(identifier, *combination)
            self.identifier = identifier
        if self.token is not None:
            self.backend.unregister(self.token)
        self.token = token
        self.combination = combination

    def close(self):
        if self.token is not None:
            self.backend.unregister(self.token)
            self.token = None
        self.backend.close()
