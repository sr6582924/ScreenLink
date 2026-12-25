import ctypes as C
from ctypes import wintypes as W
import struct
import threading

from .geometry import Screen


user = C.WinDLL("user32", use_last_error=True)
kernel = C.WinDLL("kernel32", use_last_error=True)
shell = C.WinDLL("shell32", use_last_error=True)
ULONG_PTR = C.c_size_t
LRESULT = C.c_ssize_t
HOOKPROC = C.WINFUNCTYPE(LRESULT, C.c_int, W.WPARAM, W.LPARAM)


def signature(library, name, result, *parameters):
    function = getattr(library, name)
    function.restype = result
    function.argtypes = parameters
    return function


class MouseHook(C.Structure):
    _fields_ = [("point", W.POINT), ("data", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", ULONG_PTR)]


class KeyHook(C.Structure):
    _fields_ = [("vk", W.DWORD), ("scan", W.DWORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", ULONG_PTR)]


class MouseInput(C.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG), ("data", W.DWORD),
                ("flags", W.DWORD), ("time", W.DWORD), ("extra", ULONG_PTR)]


class KeyInput(C.Structure):
    _fields_ = [("vk", W.WORD), ("scan", W.WORD), ("flags", W.DWORD),
                ("time", W.DWORD), ("extra", ULONG_PTR)]


class InputData(C.Union):
    _fields_ = [("mouse", MouseInput), ("key", KeyInput)]


class Input(C.Structure):
    _fields_ = [("kind", W.DWORD), ("data", InputData)]


install_hook = signature(user, "SetWindowsHookExW", W.HHOOK, C.c_int, HOOKPROC, W.HINSTANCE, W.DWORD)
next_hook = signature(user, "CallNextHookEx", LRESULT, W.HHOOK, C.c_int, W.WPARAM, W.LPARAM)
remove_hook = signature(user, "UnhookWindowsHookEx", W.BOOL, W.HHOOK)
send_input = signature(user, "SendInput", W.UINT, W.UINT, C.POINTER(Input), C.c_int)
get_message = signature(user, "GetMessageW", C.c_int, C.POINTER(W.MSG), W.HWND, W.UINT, W.UINT)
post_message = signature(user, "PostThreadMessageW", W.BOOL, W.DWORD, W.UINT, W.WPARAM, W.LPARAM)
module_handle = signature(kernel, "GetModuleHandleW", W.HMODULE, W.LPCWSTR)
thread_id = signature(kernel, "GetCurrentThreadId", W.DWORD)
sequence = signature(user, "GetClipboardSequenceNumber", W.DWORD)
open_clipboard = signature(user, "OpenClipboard", W.BOOL, W.HWND)
close_clipboard = signature(user, "CloseClipboard", W.BOOL)
empty_clipboard = signature(user, "EmptyClipboard", W.BOOL)
get_data = signature(user, "GetClipboardData", W.HANDLE, W.UINT)
set_data = signature(user, "SetClipboardData", W.HANDLE, W.UINT, W.HANDLE)
has_format = signature(user, "IsClipboardFormatAvailable", W.BOOL, W.UINT)
global_alloc = signature(kernel, "GlobalAlloc", W.HANDLE, W.UINT, C.c_size_t)
global_lock = signature(kernel, "GlobalLock", C.c_void_p, W.HANDLE)
global_unlock = signature(kernel, "GlobalUnlock", W.BOOL, W.HANDLE)
global_size = signature(kernel, "GlobalSize", C.c_size_t, W.HANDLE)
global_free = signature(kernel, "GlobalFree", W.HANDLE, W.HANDLE)
drag_query = signature(shell, "DragQueryFileW", W.UINT, W.HANDLE, W.UINT, W.LPWSTR, W.UINT)

CF_TEXT = 13  # CF_UNICODETEXT
CF_FILES = 15  # CF_HDROP
MOUSE_MOVE = 0x0200
MOUSE_BUTTONS = {0x0201: (1, True), 0x0202: (1, False), 0x0204: (2, True),
                 0x0205: (2, False), 0x0207: (3, True), 0x0208: (3, False)}
BUTTON_FLAGS = {(1, True): 2, (1, False): 4, (2, True): 8, (2, False): 16,
                (3, True): 32, (3, False): 64}


def prepare_gui():
    try:
        set_awareness = signature(user, "SetProcessDpiAwarenessContext", W.BOOL, W.HANDLE)
        if set_awareness(C.c_void_p(-4)):
            return
    except AttributeError:
        pass
    user.SetProcessDPIAware()


class Desktop:
    name = "win"
    relative_mouse = False

    def __init__(self, window):
        self.window = window
        self.thread = None
        self.thread_id = None
        self.running = threading.Event()
        self.error = None

    def screen(self):
        return Screen(user.GetSystemMetrics(0), user.GetSystemMetrics(1))

    def start(self, bridge):
        def mouse_callback(code, message, pointer):
            if code >= 0:
                event = C.cast(pointer, C.POINTER(MouseHook)).contents
                if not event.flags & 1:
                    block = False
                    if message == MOUSE_MOVE:
                        block = bridge.move(event.point.x, event.point.y, 0, 0)
                    elif message in MOUSE_BUTTONS:
                        block = bridge.button(*MOUSE_BUTTONS[message])
                    elif message in (0x020A, 0x020E):
                        amount = C.c_short(event.data >> 16).value
                        block = bridge.scroll(amount if message == 0x020E else 0,
                                              amount if message == 0x020A else 0)
                    if block:
                        return 1
            return next_hook(None, code, message, pointer)

        def key_callback(code, message, pointer):
            if code >= 0:
                event = C.cast(pointer, C.POINTER(KeyHook)).contents
                if not event.flags & 0x10:
                    scan = event.scan | (0x100 if event.flags & 1 else 0)
                    if bridge.key(scan, message in (0x0100, 0x0104)):
                        return 1
            return next_hook(None, code, message, pointer)

        self.thread = threading.Thread(target=self._hooks, args=(mouse_callback, key_callback), daemon=True)
        self.thread.start()
        if not self.running.wait(2) or self.error:
            raise RuntimeError(self.error or "无法启动 Windows 输入监听")

    def _hooks(self, mouse_callback, key_callback):
        callbacks = (HOOKPROC(mouse_callback), HOOKPROC(key_callback))
        handles = []
        try:
            for kind, callback in zip((14, 13), callbacks):
                handle = install_hook(kind, callback, module_handle(None), 0)
                if not handle:
                    raise C.WinError(C.get_last_error())
                handles.append(handle)
            self.thread_id = thread_id()
            msg = W.MSG()
            user.PeekMessageW(C.byref(msg), None, 0, 0, 0)
            self.running.set()
            while get_message(C.byref(msg), None, 0, 0) > 0:
                user.TranslateMessage(C.byref(msg))
                user.DispatchMessageW(C.byref(msg))
        except OSError as error:
            self.error = str(error)
        finally:
            self.thread_id = None
            for hook in handles:
                remove_hook(hook)
            self.running.set()

    def stop(self):
        if self.thread_id is not None:
            post_message(self.thread_id, 0x12, 0, 0)

    def _mouse(self, flags, x=0, y=0, data=0):
        event = Input(0, InputData(mouse=MouseInput(x, y, data, flags, 0, 0)))
        return send_input(1, C.byref(event), C.sizeof(event)) == 1

    def position(self):
        point = W.POINT()
        user.GetCursorPos(C.byref(point))
        return point.x, point.y

    def warp(self, x, y):
        # The low-level hook may call this while handling an event. SetCursorPos
        # avoids a synchronous SendInput round trip on the hook thread.
        user.SetCursorPos(x, y)

    def move_to(self, x, y):
        left, top = user.GetSystemMetrics(76), user.GetSystemMetrics(77)
        width, height = user.GetSystemMetrics(78), user.GetSystemMetrics(79)
        x = min(65535, ((x - left) * 65536 + width - 1) // max(1, width))
        y = min(65535, ((y - top) * 65536 + height - 1) // max(1, height))
        self._mouse(0xC001, x, y)

    def inject_button(self, button, down):
        self._mouse(BUTTON_FLAGS[button, down])

    def inject_scroll(self, dx, dy):
        if dx:
            self._mouse(0x1000, data=dx)
        if dy:
            self._mouse(0x0800, data=dy)

    def inject_key(self, scan, down):
        flags = 0x8 | bool(scan & 0x100) | (0 if down else 0x2)
        event = Input(1, InputData(key=KeyInput(0, scan & 0xFF, flags, 0, 0)))
        send_input(1, C.byref(event), C.sizeof(event))

    def sequence(self):
        return sequence()

    def read_clipboard(self):
        if not open_clipboard(self.window):
            raise BlockingIOError("剪贴板正在使用")
        try:
            if has_format(CF_FILES):
                handle = get_data(CF_FILES)
                if not handle:
                    raise BlockingIOError("文件剪贴板尚未就绪")
                count = drag_query(handle, 0xFFFFFFFF, None, 0)
                if count > 128:
                    raise ValueError("一次最多共享 128 个文件")
                paths = []
                for index in range(count):
                    size = drag_query(handle, index, None, 0)
                    buffer = C.create_unicode_buffer(size + 1)
                    drag_query(handle, index, buffer, len(buffer))
                    paths.append(buffer.value)
                return "files", tuple(paths)
            if has_format(CF_TEXT):
                handle = get_data(CF_TEXT)
                if not handle or not (pointer := global_lock(handle)):
                    raise BlockingIOError("文本剪贴板尚未就绪")
                try:
                    size = global_size(handle)
                    if size > 512 * 1024:
                        raise ValueError("剪贴板文本过大")
                    return "text", C.wstring_at(pointer, size // 2).split("\0", 1)[0]
                finally:
                    global_unlock(handle)
            return None
        finally:
            close_clipboard()

    def write_clipboard(self, item, expected=None):
        if item.kind == "text":
            text = item.value.replace("\r\n", "\n").replace("\n", "\r\n")
            fmt, data = CF_TEXT, (text + "\0").encode("utf-16-le")
        else:
            names = "\0".join(str(path) for path in item.value) + "\0\0"
            fmt, data = CF_FILES, struct.pack("<IiiII", 20, 0, 0, 0, 1) + names.encode("utf-16-le")
        if not open_clipboard(self.window):
            raise BlockingIOError("剪贴板正在使用")
        handle = None
        try:
            if expected is not None and sequence() != expected:
                return None
            handle = global_alloc(2, len(data))
            if not handle or not (pointer := global_lock(handle)):
                raise C.WinError(C.get_last_error())
            C.memmove(pointer, data, len(data))
            global_unlock(handle)
            if not empty_clipboard() or not set_data(fmt, handle):
                raise C.WinError(C.get_last_error())
            handle = None
            return sequence()
        finally:
            if handle:
                global_free(handle)
            close_clipboard()
