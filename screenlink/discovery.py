from dataclasses import dataclass
import ipaddress
import json
import re
import secrets
import socket
import threading
import time


PORT = 47832
GROUP = "239.255.47.83"
VERSION = 1
LIMIT = 1024
ANNOUNCE_INTERVAL = 2
DEVICE_TTL = 8
ID = re.compile(r"[a-f0-9]{32}\Z")


def random_name():
    first = secrets.choice(("晴空", "薄荷", "星光", "青竹", "琥珀", "白雪", "晚霞", "月光"))
    second = secrets.choice(("海獭", "松鼠", "云雀", "熊猫", "小鹿", "海豚", "雪兔", "雨燕"))
    return f"{first}{second}-{secrets.randbelow(100):02d}"


@dataclass(frozen=True)
class Device:
    identifier: str
    name: str
    platform: str
    address: str


def valid_id(value):
    return isinstance(value, str) and bool(ID.fullmatch(value))


def decode_packet(payload, address):
    if len(payload) > LIMIT:
        return None
    try:
        message = json.loads(payload)
        ip = ipaddress.IPv4Address(address)
    except (ValueError, RecursionError):
        return None
    if not isinstance(message, dict) or ip.is_unspecified or ip.is_multicast:
        return None
    if message.get("app") != "ScreenLink" or message.get("v") != VERSION:
        return None
    kind, identifier = message.get("kind"), message.get("id")
    name, platform = message.get("name"), message.get("platform")
    if (kind not in ("announce", "reply") or not valid_id(identifier)
            or not isinstance(name, str) or not 0 < len(name) <= 32 or not name.isprintable()
            or platform not in ("win", "mac")):
        return None
    return kind, Device(identifier, name, platform, str(ip))


class Discovery:
    def __init__(self, *, identity, name, platform, addresses, post):
        self.identity = identity
        self.name = name
        self.platform = platform
        self.addresses = [ip for ip in addresses if not ip.startswith("127.")]
        self.post = post
        self.stopped = threading.Event()

    def start(self):
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.stopped.set()

    def _send(self, sock, kind, address):
        message = {"app": "ScreenLink", "v": VERSION, "kind": kind, "id": self.identity,
                   "name": self.name, "platform": self.platform}
        try:
            sock.sendto(json.dumps(message, ensure_ascii=False).encode(), (address, PORT))
        except OSError:
            pass

    def _run(self):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.bind(("", PORT))
                sock.settimeout(0.20)
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
                for address in self.addresses or ["0.0.0.0"]:
                    try:
                        membership = socket.inet_aton(GROUP) + socket.inet_aton(address)
                        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, membership)
                    except OSError:
                        continue
                self._loop(sock)
        except OSError as error:
            if not self.stopped.is_set():
                self.post("discovery-error", str(error))

    def _announce(self, sock):
        self._send(sock, "announce", "255.255.255.255")
        for address in self.addresses or ["0.0.0.0"]:
            try:
                sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
            except OSError:
                continue
            self._send(sock, "announce", GROUP)

    def _loop(self, sock):
        devices = {}
        next_announce = 0
        while not self.stopped.is_set():
            now = time.monotonic()
            if now >= next_announce:
                self._announce(sock)
                next_announce = now + ANNOUNCE_INTERVAL
            for identifier, (device, seen) in tuple(devices.items()):
                if now - seen > DEVICE_TTL:
                    del devices[identifier]
                    self.post("device-left", device.identifier)
            try:
                payload, (address, _port) = sock.recvfrom(65535)
            except TimeoutError:
                continue
            except ConnectionResetError:
                continue
            decoded = decode_packet(payload, address)
            if decoded is None:
                continue
            kind, device = decoded
            if device.identifier == self.identity:
                continue
            old = devices.get(device.identifier)
            if len(devices) >= 128 and old is None:
                continue
            if old is None or old[0] != device:
                self.post("device-seen", device)
            devices[device.identifier] = device, now
            if old is None and kind == "announce":
                self._send(sock, "reply", device.address)
