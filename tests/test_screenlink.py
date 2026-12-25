from pathlib import Path
import json
import queue
import secrets
import tempfile
import time
import unittest

from screenlink.bridge import Bridge
from screenlink.discovery import decode_packet
from screenlink.geometry import OPPOSITE, Screen
from screenlink.keys import F12
from screenlink.network import Connection, Password, ProtocolError
from screenlink.transfer import ClipboardTransfer, portable_name


class TestDesktop:
    def __init__(self, name):
        self.name = name
        self.relative_mouse = name == "mac"
        self.point = self.screen().center
        self.actions = []

    def screen(self):
        return Screen(1200, 800) if self.name == "mac" else Screen(1920, 1080)

    def position(self):
        return self.point

    def warp(self, x, y):
        self.point = (x, y)

    move_to = warp

    def inject_key(self, code, down):
        self.actions.append(("key", code, down))

    def inject_button(self, code, down):
        self.actions.append(("button", code, down))

    def inject_scroll(self, x, y):
        self.actions.append(("scroll", x, y))


def wait_for(events, kind, timeout=4):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        source, event, data = events.get(timeout=max(0.01, end - time.monotonic()))
        if event == kind:
            return source, data
        if event == "closed":
            raise AssertionError(f"Unexpected disconnect: {data}")
    raise AssertionError(f"Missing event: {kind}")


class ScreenLinkTests(unittest.TestCase):
    def start_pair(self, password=None):
        host_events, guest_events = queue.Queue(), queue.Queue()
        host = Connection(host=True, platform="win", name="松鼠-Win", identity=secrets.token_hex(16),
                          password=password, port=0, post=lambda *message: host_events.put(message))
        self.addCleanup(host.wait, 1)
        self.addCleanup(host.stop)
        host.start("127.0.0.1")
        _, port = wait_for(host_events, "listening")
        guest = Connection(host=False, platform="mac", name="海豚-Mac", identity=secrets.token_hex(16),
                           expected=host.identity, port=port, post=lambda *message: guest_events.put(message))
        self.addCleanup(guest.wait, 1)
        self.addCleanup(guest.stop)
        guest.start("127.0.0.1")
        _, host_code = wait_for(host_events, "verify")
        _, guest_code = wait_for(guest_events, "verify")
        self.assertEqual(host_code, guest_code)
        self.assertEqual(host.peer_name, "海豚-Mac")
        self.assertEqual(guest.peer_name, "松鼠-Win")
        return host, guest, host_events, guest_events

    def pair(self):
        password = "ScreenLink 示例密码"
        host, guest, host_events, guest_events = self.start_pair(Password.create(password))
        host.confirm()
        with self.assertRaises(queue.Empty):
            guest_events.get(timeout=0.25)
        guest.confirm()
        wait_for(guest_events, "password-required")
        guest.provide_password(password)
        wait_for(host_events, "connected")
        wait_for(guest_events, "connected")
        return host, guest, host_events, guest_events

    def test_pairing_switch_input_and_clipboard_in_both_directions(self):
        host, guest, host_events, guest_events = self.pair()
        win = Bridge(TestDesktop("win"), lambda *_: None)
        mac = Bridge(TestDesktop("mac"), lambda *_: None)
        win.connect(host, "right")
        mac.connect(guest, "right")

        def deliver(bridge, events):
            _, message = wait_for(events, "control")
            bridge.handle(message)

        deliver(mac, guest_events)
        self.assertEqual(mac.edge, "left")
        self.assertTrue(win.move(1917, 540, 0, 0))
        win.park(win.driving)
        deliver(mac, guest_events)
        self.assertEqual(mac.desktop.point, (8, 400))
        self.assertTrue(win.move(972, 550, 0, 0))
        deliver(mac, guest_events)
        self.assertEqual(mac.desktop.point, (20, 410))
        self.assertTrue(win.key(0x1D, True))
        deliver(mac, guest_events)
        self.assertEqual(mac.desktop.actions[-1], ("key", 0x15B, True))
        self.assertTrue(win.key(F12, True))
        win.cancel()
        deliver(mac, guest_events)
        self.assertEqual(mac.desktop.actions[-1], ("key", 0x15B, False))
        self.assertTrue(win.key(0x1D, False))
        self.assertTrue(win.key(F12, False))

        mac.set_edge("up")
        deliver(win, host_events)
        deliver(mac, guest_events)
        self.assertEqual((mac.edge, win.edge), ("up", "down"))
        mac.until = win.until = 0
        self.assertTrue(mac.move(600, 0, 0, -5))
        mac.park(mac.driving)
        deliver(win, host_events)
        self.assertEqual(win.desktop.point, (960, 1071))
        self.assertTrue(mac.button(1, True))
        deliver(win, host_events)
        self.assertEqual(win.desktop.actions[-1], ("button", 1, True))
        self.assertTrue(mac.button(1, False))
        deliver(win, host_events)
        self.assertTrue(mac.move(600, 400, 0, 15))
        deliver(win, host_events)
        deliver(mac, guest_events)
        self.assertIsNone(mac.driving)
        self.assertIsNone(win.receiving)

        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            outgoing = base / "source"
            outgoing.mkdir()
            sample = outgoing / "样本.txt"
            sample.write_bytes(b"screenlink\x00" * 50000)
            empty = outgoing / "empty.txt"
            empty.touch()
            to_guest = ClipboardTransfer(host, base / "host")
            to_host = ClipboardTransfer(guest, base / "guest")
            to_guest.start()
            to_host.start()
            for sender, sender_events, receiver_events in ((to_guest, host_events, guest_events),
                                                           (to_host, guest_events, host_events)):
                sender.offer(("text", "Mac ↔ Windows\n剪贴板"))
                _, item = wait_for(receiver_events, "clipboard-item")
                self.assertEqual(item.value, "Mac ↔ Windows\n剪贴板")
                sender.offer(("files", (sample, empty)))
                _, started_sending = wait_for(sender_events, "file-progress")
                _, started_receiving = wait_for(receiver_events, "file-progress")
                for direction, progress in (("send", started_sending), ("receive", started_receiving)):
                    self.assertEqual((progress.direction, progress.completed, progress.total, progress.percent),
                                     (direction, 0, sample.stat().st_size, 0))
                    events = sender_events if direction == "send" else receiver_events
                    while progress.completed < progress.total:
                        _, progress = wait_for(events, "file-progress")
                        self.assertEqual(progress.direction, direction)
                    self.assertEqual(progress.percent, 99)
                _, sent_id = wait_for(sender_events, "file-sent")
                self.assertEqual(sent_id, started_sending.transfer_id)
                _, item = wait_for(receiver_events, "clipboard-item")
                self.assertEqual(item.transfer_id, started_receiving.transfer_id)
                self.assertEqual([path.name for path in item.value], [sample.name, empty.name])
                self.assertEqual([path.read_bytes() for path in item.value], [sample.read_bytes(), b""])
                item.discard()

    def test_each_edge_preserves_crossing_coordinate(self):
        for edge, point, motion in (("left", (0, 300), (-2, 0)), ("right", (1199, 300), (2, 0)),
                                    ("up", (350, 0), (0, -2)), ("down", (350, 799), (0, 2))):
            source = Screen(1200, 800)
            target = Screen(2000, 1400)
            self.assertTrue(source.crosses(edge, *point, *motion))
            ratio = source.fraction(edge, *point)
            x, y = target.entry(OPPOSITE[edge], ratio)
            self.assertAlmostEqual(target.fraction(OPPOSITE[edge], x, y), ratio, places=3)

    def test_absolute_pointer_can_enter_from_a_narrow_edge_band(self):
        display = Screen(1200, 800)
        for edge, previous, current in (("left", (40, 300), (2, 300)),
                                        ("right", (1160, 300), (1197, 300)),
                                        ("up", (350, 40), (350, 2)),
                                        ("down", (350, 760), (350, 797))):
            with self.subTest(edge=edge):
                self.assertEqual(display.absolute_exit(edge, previous, current), current)
                self.assertIsNone(display.absolute_exit(edge, current, previous))
        self.assertIsNone(display.absolute_exit("right", (1197, 300), (1197, 350)))
        self.assertIsNone(display.absolute_exit("right", (1150, 300), (1190, 350)))

    def test_absolute_pointer_jump_preserves_position_on_the_correct_edge(self):
        display = Screen(1200, 800)
        self.assertEqual(display.absolute_exit("right", (1189, 390), (1209, 410)), (1199, 400))
        self.assertEqual(display.absolute_exit("up", (350, 10), (370, -10)), (360, 0))
        self.assertIsNone(display.absolute_exit("right", (1190, 20), (1200, -30)))

    def test_discovery_uses_sender_address_and_validates_names(self):
        identity = secrets.token_hex(16)
        packet = {"app": "ScreenLink", "v": 1, "kind": "announce", "id": identity,
                  "name": "晴空小鹿-08", "platform": "mac", "address": "10.0.0.20"}
        kind, device = decode_packet(json.dumps(packet).encode(), "192.168.1.35")
        self.assertEqual((kind, device.name, device.address), ("announce", "晴空小鹿-08", "192.168.1.35"))
        packet["name"] = "非法\n换行"
        self.assertIsNone(decode_packet(json.dumps(packet).encode(), "192.168.1.35"))

    def test_rejects_incorrect_connection_password(self):
        password = Password.create("correct-password")
        self.assertNotIn("correct-password", password.setting())
        host, guest, host_events, guest_events = self.start_pair(Password.from_setting(password.setting()))
        host.confirm()
        guest.confirm()
        wait_for(guest_events, "password-required")
        guest.provide_password("incorrect-password")
        self.assertEqual(host_events.get(timeout=4)[1:], ("closed", "对方输入的连接密码不正确"))
        self.assertEqual(guest_events.get(timeout=4)[1:], ("closed", "连接密码不正确"))

    def test_copy_names_reject_invalid_values(self):
        for name in ("..", "../data", "a\\b", "a\0b"):
            with self.subTest(name=name), self.assertRaises(ProtocolError):
                portable_name(name)
        self.assertEqual(portable_name("CON.txt"), "_CON.txt")


if __name__ == "__main__":
    unittest.main()
