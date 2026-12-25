import math
import secrets
import threading
import time

from .geometry import OPPOSITE
from .keys import F12, SWAP_COMMAND
from .network import ProtocolError


def integer(message, name, low, high):
    value = message.get(name)
    if type(value) is not int or not low <= value <= high:
        raise ProtocolError("输入消息无效")
    return value


def fraction(message):
    value = message.get("fraction")
    if type(value) not in (int, float) or not 0 <= value <= 1 or not math.isfinite(value):
        raise ProtocolError("屏幕坐标无效")
    return value


def edge_of(message):
    edge = message.get("edge")
    if not isinstance(edge, str) or edge not in OPPOSITE:
        raise ProtocolError("屏幕方向无效")
    return edge


class Bridge:
    def __init__(self, desktop, post):
        self.desktop = desktop
        self.post = post
        self.lock = threading.RLock()
        self.connection = None
        self.edge = "right"
        self.ready = False
        self.suspended = False
        self.screen = desktop.screen()
        self.last = desktop.position()
        self.until = 0
        self.driving = None
        self.receiving = None
        self.parked = False
        self.remote_position = (0, 0)
        self.entry_fraction = 0.5
        self.held_keys = set()
        self.held_buttons = set()
        self.remote_keys = set()
        self.remote_buttons = set()
        self.swallowed_keys = set()
        self.swallowed_buttons = set()

    def connect(self, connection, edge):
        with self.lock:
            self.connection = connection
            self.screen = self.desktop.screen()
            self.edge = edge
            self.ready = connection.host
            self.last = self.desktop.position()
            if connection.host:
                self._send("layout", edge=OPPOSITE[edge])

    def set_edge(self, edge):
        with self.lock:
            connection = self.connection
            if connection is None:
                self.edge = edge
                return
            if not connection.host:
                self._send("layout-request", edge=edge)
                return
        self._apply_edge(edge)
        self._send("layout", edge=OPPOSITE[edge])

    def _apply_edge(self, edge):
        self.cancel()
        with self.lock:
            self.edge = edge
            self.last = self.desktop.position()
            self.screen = self.desktop.screen()
            self.ready = True
        self.post("layout", edge)

    def disconnect(self):
        with self.lock:
            self.ready = False
            self.connection = None
        self.cancel()

    def set_suspended(self, suspended):
        with self.lock:
            self.suspended = suspended
            self.last = self.desktop.position()
        if suspended:
            self.cancel()

    def _send(self, kind, **values):
        connection = self.connection
        if connection is not None:
            return connection.send({"type": kind, **values})
        return False

    def interrupt(self):
        with self.lock:
            self.until = time.monotonic() + 0.8
        self.post("cancel-input", None)

    def cancel(self):
        with self.lock:
            driving, receiving = self.driving, self.receiving
            if driving is not None:
                self._send("cancel", gesture=driving)
            if receiving is not None:
                self._send("return", gesture=receiving, fraction=self.entry_fraction)
        if driving is not None:
            self._finish_drive(self.entry_fraction)
        if receiving is not None:
            self._finish_receive()

    def park(self, gesture):
        with self.lock:
            if gesture != self.driving:
                return
            x, y = self.screen.center
        self.desktop.warp(x, y)
        with self.lock:
            if gesture == self.driving:
                self.parked = True

    def move(self, x, y, dx, dy):
        with self.lock:
            previous = self.last
            self.last = x, y
            if self.driving is not None:
                if self.connection is None or self.connection.stopped.is_set():
                    return False
                if self.parked:
                    if not self.desktop.relative_mouse:
                        center_x, center_y = self.screen.center
                        dx, dy = x - center_x, y - center_y
                    if dx or dy:
                        self._send("move", gesture=self.driving, dx=dx, dy=dy)
                return True
            if (not self.ready or self.suspended or self.receiving is not None or time.monotonic() < self.until
                    or self.held_keys or self.held_buttons):
                return False
            if self.desktop.relative_mouse:
                if not self.screen.contains(x, y) or not self.screen.crosses(self.edge, x, y, dx, dy):
                    return False
                exit_point = (x, y)
            else:
                exit_point = self.screen.absolute_exit(self.edge, previous, (x, y))
                if exit_point is None:
                    return False
            gesture = secrets.token_hex(8)
            position = self.screen.fraction(self.edge, *exit_point)
            if not self._send("enter", gesture=gesture, edge=OPPOSITE[self.edge], fraction=position):
                return False
            self.entry_fraction = position
            self.driving = gesture
            self.parked = False
            self.post("park", gesture)
            return True

    def key(self, scan, down):
        with self.lock:
            if scan == F12 and ((down and (self.driving is not None or self.receiving is not None))
                                or scan in self.swallowed_keys):
                if down:
                    if scan not in self.swallowed_keys:
                        self.swallowed_keys.add(scan)
                        self.interrupt()
                else:
                    self.swallowed_keys.discard(scan)
                return True
            return self._digital("key", scan, down, self.held_keys, self.swallowed_keys)

    def button(self, button, down):
        with self.lock:
            return self._digital("button", button, down, self.held_buttons, self.swallowed_buttons)

    def _digital(self, kind, code, down, held, swallowed):
        if self.driving is not None:
            if down:
                swallowed.add(code)
            else:
                swallowed.discard(code)
            self._send(kind, gesture=self.driving, code=code, down=down)
            return True
        if code in swallowed:
            if not down:
                swallowed.discard(code)
            return True
        if down:
            held.add(code)
        else:
            held.discard(code)
        return False

    def scroll(self, dx, dy):
        with self.lock:
            if self.driving is None:
                return False
            self._send("scroll", gesture=self.driving, dx=dx, dy=dy)
            return True

    def handle(self, message):
        kind = message["type"]
        if kind == "layout" and not self.connection.host:
            self._apply_edge(edge_of(message))
            return
        if kind == "layout-request" and self.connection.host:
            self.set_edge(OPPOSITE[edge_of(message)])
            return
        gesture = message.get("gesture")
        if not isinstance(gesture, str) or len(gesture) != 16:
            raise ProtocolError("输入会话无效")
        if kind == "enter":
            self._enter(gesture, edge_of(message), fraction(message))
        elif kind == "return":
            if gesture == self.driving:
                self._finish_drive(fraction(message))
        elif kind == "cancel":
            if gesture == self.receiving:
                self._finish_receive()
        elif gesture == self.receiving:
            self._apply_input(kind, message)

    def _enter(self, gesture, edge, position):
        with self.lock:
            active = self.driving
            if (not self.ready or self.suspended or edge != self.edge or self.receiving is not None
                    or (active and self.connection.host)):
                self._send("return", gesture=gesture, fraction=position)
                return
        if active:
            self._finish_drive(self.entry_fraction)
        with self.lock:
            self.receiving = gesture
            self.entry_fraction = position
            self.remote_position = self.screen.entry(edge, position)
        self.desktop.move_to(*self.remote_position)
        self.post("focus", "正在接收对方键鼠 · F12 收回")

    def _apply_input(self, kind, message):
        if kind == "move":
            dx, dy = (integer(message, axis, -32768, 32768) for axis in ("dx", "dy"))
            x, y = self.remote_position
            x, y = x + dx, y + dy
            if not self.remote_buttons and self.screen.crosses(self.edge, x, y, dx, dy):
                self._send("return", gesture=self.receiving, fraction=self.screen.fraction(self.edge, x, y))
                self._finish_receive()
                return
            self.remote_position = self.screen.clamp(x, y)
            self.desktop.move_to(*self.remote_position)
        elif kind == "scroll":
            dx, dy = (integer(message, axis, -32768, 32768) for axis in ("dx", "dy"))
            self.desktop.inject_scroll(dx, dy)
        elif kind in ("key", "button"):
            down = message.get("down")
            if type(down) is not bool:
                raise ProtocolError("按键状态无效")
            if kind == "key":
                code = integer(message, "code", 0, 0x1FF)
                if self.desktop.name != self.connection.peer:
                    code = SWAP_COMMAND.get(code, code)
                held, inject = self.remote_keys, self.desktop.inject_key
            else:
                code = integer(message, "code", 1, 3)
                held, inject = self.remote_buttons, self.desktop.inject_button
            if down:
                held.add(code)
            else:
                held.discard(code)
            inject(code, down)

    def _finish_drive(self, position):
        with self.lock:
            self.driving = None
            self.parked = False
            self.until = time.monotonic() + 0.4
            x, y = self.screen.entry(self.edge, position)
            self.last = x, y
        self.desktop.warp(x, y)
        self.post("focus", "键鼠在本机")

    def _finish_receive(self):
        with self.lock:
            self.receiving = None
            self.until = time.monotonic() + 0.4
        for key in tuple(self.remote_keys):
            self.desktop.inject_key(key, False)
        for button in tuple(self.remote_buttons):
            self.desktop.inject_button(button, False)
        self.remote_keys.clear()
        self.remote_buttons.clear()
        self.post("focus", "键鼠在本机")
