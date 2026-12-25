import threading
import time

import AppKit as A
import Quartz as Q
from CoreFoundation import (
    CFMachPortCreateRunLoopSource, CFRunLoopAddSource, CFRunLoopGetCurrent,
    CFRunLoopRun, CFRunLoopStop, kCFRunLoopCommonModes,
)
from Foundation import NSURL

from .geometry import Screen
from .keys import MAC_TO_SCAN, SCAN_TO_MAC
from .permissions import KEYBOARD_PERMISSIONS, PermissionRequired


MARK = 0x534C494E4B
MOVE_EVENTS = {Q.kCGEventMouseMoved, Q.kCGEventLeftMouseDragged, Q.kCGEventRightMouseDragged,
               Q.kCGEventOtherMouseDragged}
CLICK_EVENTS = {Q.kCGEventLeftMouseDown: (1, True), Q.kCGEventLeftMouseUp: (1, False),
                Q.kCGEventRightMouseDown: (2, True), Q.kCGEventRightMouseUp: (2, False),
                Q.kCGEventOtherMouseDown: (3, True), Q.kCGEventOtherMouseUp: (3, False)}
BUTTON_EVENTS = {value: key for key, value in CLICK_EVENTS.items()}
DRAG_EVENTS = {1: Q.kCGEventLeftMouseDragged, 2: Q.kCGEventRightMouseDragged,
               3: Q.kCGEventOtherMouseDragged}
KEY_EVENTS = {Q.kCGEventKeyDown, Q.kCGEventKeyUp, Q.kCGEventFlagsChanged}
MODIFIERS = {54: Q.kCGEventFlagMaskCommand, 55: Q.kCGEventFlagMaskCommand,
             56: Q.kCGEventFlagMaskShift, 60: Q.kCGEventFlagMaskShift,
             58: Q.kCGEventFlagMaskAlternate, 61: Q.kCGEventFlagMaskAlternate,
             59: Q.kCGEventFlagMaskControl, 62: Q.kCGEventFlagMaskControl}


class Desktop:
    name = "mac"
    relative_mouse = True

    def __init__(self, _window):
        self.board = A.NSPasteboard.generalPasteboard()
        self.buttons = set()
        self.modifiers = set()
        self.local_modifiers = set()
        self.last_click = {}
        self.click_count = {}
        self.running = threading.Event()
        self.loop = None
        self.tap = None

    def screen(self):
        bounds = Q.CGDisplayBounds(Q.CGMainDisplayID())
        return Screen(int(bounds.size.width), int(bounds.size.height))

    def start(self, bridge):
        missing = [permission for permission in KEYBOARD_PERMISSIONS if not permission.granted()]
        if missing:
            raise PermissionRequired(missing)
        threading.Thread(target=self._events, args=(bridge,), daemon=True).start()
        if not self.running.wait(2) or self.tap is None:
            raise RuntimeError("无法启动 macOS 输入监听，请检查辅助功能和输入监控权限。")

    def _events(self, bridge):
        def event_callback(_proxy, kind, event, _context):
            if kind in (Q.kCGEventTapDisabledByTimeout, Q.kCGEventTapDisabledByUserInput):
                bridge.interrupt()
                Q.CGEventTapEnable(self.tap, True)
                return event
            field = Q.CGEventGetIntegerValueField
            if field(event, Q.kCGEventSourceUserData) == MARK:
                return event
            block = False
            if kind in MOVE_EVENTS:
                pos = Q.CGEventGetLocation(event)
                block = bridge.move(round(pos.x), round(pos.y), field(event, Q.kCGMouseEventDeltaX),
                                    field(event, Q.kCGMouseEventDeltaY))
            elif kind in CLICK_EVENTS:
                if kind not in (Q.kCGEventOtherMouseDown, Q.kCGEventOtherMouseUp) or field(event, Q.kCGMouseEventButtonNumber) == 2:
                    block = bridge.button(*CLICK_EVENTS[kind])
            elif kind == Q.kCGEventScrollWheel:
                dx = -field(event, Q.kCGScrollWheelEventDeltaAxis2) * 120
                dy = field(event, Q.kCGScrollWheelEventDeltaAxis1) * 120
                if not (dx or dy):
                    dx = -field(event, Q.kCGScrollWheelEventPointDeltaAxis2) * 8
                    dy = field(event, Q.kCGScrollWheelEventPointDeltaAxis1) * 8
                block = bridge.scroll(dx, dy)
            elif kind in KEY_EVENTS:
                code = field(event, Q.kCGKeyboardEventKeycode)
                scan = MAC_TO_SCAN.get(code)
                if kind == Q.kCGEventFlagsChanged and code == 57:
                    block = bridge.key(scan, True)
                    bridge.key(scan, False)
                elif kind == Q.kCGEventFlagsChanged and code in MODIFIERS:
                    down = code not in self.local_modifiers and bool(Q.CGEventGetFlags(event) & MODIFIERS[code])
                    if down:
                        self.local_modifiers.add(code)
                    else:
                        self.local_modifiers.discard(code)
                    block = bridge.key(scan, down)
                elif scan is not None:
                    block = bridge.key(scan, kind == Q.kCGEventKeyDown)
            return None if block else event

        event_types = MOVE_EVENTS | set(CLICK_EVENTS) | KEY_EVENTS | {Q.kCGEventScrollWheel}
        mask = sum(1 << kind for kind in event_types)
        self.tap = Q.CGEventTapCreate(Q.kCGSessionEventTap, Q.kCGHeadInsertEventTap,
                                     Q.kCGEventTapOptionDefault, mask, event_callback, None)
        if self.tap is None:
            self.running.set()
            return
        source = CFMachPortCreateRunLoopSource(None, self.tap, 0)
        self.loop = CFRunLoopGetCurrent()
        CFRunLoopAddSource(self.loop, source, kCFRunLoopCommonModes)
        Q.CGEventTapEnable(self.tap, True)
        self.running.set()
        CFRunLoopRun()
        Q.CGEventTapEnable(self.tap, False)
        self.loop = None

    def stop(self):
        if self.loop is not None:
            CFRunLoopStop(self.loop)

    def position(self):
        point = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return round(point.x), round(point.y)

    def warp(self, x, y):
        Q.CGWarpMouseCursorPosition((x, y))

    def _post(self, event):
        flags = 0
        for code in self.modifiers:
            flags |= MODIFIERS[code]
        Q.CGEventSetFlags(event, flags)
        Q.CGEventSetIntegerValueField(event, Q.kCGEventSourceUserData, MARK)
        Q.CGEventPost(Q.kCGSessionEventTap, event)

    def move_to(self, x, y):
        button = min(self.buttons, default=1)
        kind = DRAG_EVENTS[button] if self.buttons else Q.kCGEventMouseMoved
        self._post(Q.CGEventCreateMouseEvent(None, kind, (x, y), button - 1))

    def inject_button(self, button, down):
        position = self.position()
        if down:
            self.buttons.add(button)
            now = time.monotonic()
            last, previous = self.last_click.get(button, (0, position))
            nearby = max(abs(position[0] - previous[0]), abs(position[1] - previous[1])) <= 4
            repeats = nearby and now - last <= A.NSEvent.doubleClickInterval()
            self.click_count[button] = min(3, self.click_count.get(button, 0) + 1) if repeats else 1
            self.last_click[button] = now, position
        else:
            self.buttons.discard(button)
        event = Q.CGEventCreateMouseEvent(None, BUTTON_EVENTS[button, down], position, button - 1)
        Q.CGEventSetIntegerValueField(event, Q.kCGMouseEventClickState, self.click_count.get(button, 1))
        self._post(event)

    def inject_scroll(self, dx, dy):
        if dx or dy:
            self._post(Q.CGEventCreateScrollWheelEvent2(None, Q.kCGScrollEventUnitPixel, 2,
                                                       round(dy / 4), round(-dx / 4), 0))

    def inject_key(self, scan, down):
        code = SCAN_TO_MAC.get(scan)
        if code is None:
            return
        event = Q.CGEventCreateKeyboardEvent(None, code, down)
        if code in MODIFIERS:
            if down:
                self.modifiers.add(code)
            else:
                self.modifiers.discard(code)
            Q.CGEventSetType(event, Q.kCGEventFlagsChanged)
        self._post(event)

    def sequence(self):
        return self.board.changeCount()

    def read_clipboard(self):
        paths = self.board.readObjectsForClasses_options_([NSURL], {A.NSPasteboardURLReadingFileURLsOnlyKey: True})
        if paths:
            return "files", tuple(str(url.path()) for url in paths)
        value = self.board.stringForType_(A.NSPasteboardTypeString)
        return None if value is None else ("text", str(value))

    def write_clipboard(self, item, expected=None):
        if expected is not None and self.sequence() != expected:
            return None
        self.board.clearContents()
        if item.kind == "text":
            ok = self.board.setString_forType_(item.value.replace("\r\n", "\n"), A.NSPasteboardTypeString)
        else:
            ok = self.board.writeObjects_([NSURL.fileURLWithPath_(str(path)) for path in item.value])
        if not ok:
            raise OSError("写入 macOS 剪贴板失败")
        return self.sequence()
