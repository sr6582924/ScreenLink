from dataclasses import dataclass
from contextlib import ExitStack
from datetime import datetime, timedelta, timezone
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import queue
import re
import secrets
import select
import socket
import ssl
import struct
import tempfile
import threading
import time

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID


PORT = 47831
MAX_CONTROL = 4096
MAX_METADATA = 1024 * 1024 + 4096
HEADER = struct.Struct("!I")
VERSION = 2
CHANNELS = ("control", "to-host", "to-guest")


class ProtocolError(ValueError):
    pass


def local_addresses():
    addresses = {"127.0.0.1"}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            addresses.add(probe.getsockname()[0])
        except OSError:
            pass
    try:
        addresses.update(socket.gethostbyname_ex(socket.gethostname())[2])
    except OSError:
        pass
    return sorted(addresses, key=lambda ip: (ip.startswith("127."), not ipaddress.ip_address(ip).is_private, ip))


def encode(message, limit=MAX_METADATA):
    payload = json.dumps(message, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()
    if len(payload) > limit:
        raise ProtocolError("消息过大")
    return HEADER.pack(len(payload)) + payload


def decode(payload):
    try:
        message = json.loads(payload)
    except (ValueError, RecursionError) as error:
        raise ProtocolError("消息格式错误") from error
    if not isinstance(message, dict) or not isinstance(message.get("type"), str):
        raise ProtocolError("消息类型无效")
    return message


def read_exact(sock, size):
    result = bytearray()
    while len(result) < size:
        chunk = sock.recv(size - len(result))
        if not chunk:
            raise EOFError("对方已断开")
        result.extend(chunk)
    return result


def read_message(sock, limit=MAX_METADATA):
    size, = HEADER.unpack(read_exact(sock, HEADER.size))
    if not 0 < size <= limit:
        raise ProtocolError("消息长度无效")
    return decode(read_exact(sock, size))


def server_identity():
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ScreenLink pairing")])
    now = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
            .public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(minutes=1)).not_valid_after(now + timedelta(days=1))
            .sign(key, hashes.SHA256()))
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_3
    with tempfile.TemporaryDirectory() as directory:
        cert_file = Path(directory) / "cert.pem"
        key_file = Path(directory) / "key.pem"
        cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
        with open(key_file, "xb", opener=lambda path, flags: os.open(path, flags, 0o600)) as file:
            file.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                         serialization.NoEncryption()))
        context.load_cert_chain(cert_file, key_file)
    return context, hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).digest()


def hex_bytes(value, count):
    if not isinstance(value, str) or len(value) != 2 * count:
        raise ProtocolError("配对消息无效")
    try:
        result = bytes.fromhex(value)
    except ValueError as error:
        raise ProtocolError("配对消息无效") from error
    if len(result) != count:
        raise ProtocolError("配对消息无效")
    return result


@dataclass(frozen=True)
class Password:
    salt: bytes
    digest: bytes

    @classmethod
    def create(cls, value):
        salt = secrets.token_bytes(16)
        return cls(salt, cls._derive(value, salt))

    @classmethod
    def from_setting(cls, setting):
        if not setting:
            return None
        try:
            salt, digest = setting.split(":")
            return cls(hex_bytes(salt, 16), hex_bytes(digest, 32))
        except ValueError:
            return None

    @staticmethod
    def _derive(value, salt):
        return hashlib.pbkdf2_hmac("sha256", value.encode(), salt, 600_000)

    def setting(self):
        return f"{self.salt.hex()}:{self.digest.hex()}"

    def matches(self, value):
        return secrets.compare_digest(self.digest, self._derive(value, self.salt))


class Connection:
    def __init__(self, *, host, platform, name, identity, post, password=None, expected=None, port=PORT):
        self.host = host
        self.platform = platform
        self.name = name
        self.identity = identity
        self.post = post
        self.password = password
        self.expected = expected
        self.port = port
        self.stopped = threading.Event()
        self.confirmed = threading.Event()
        self.password_reply = queue.Queue(maxsize=1)
        self.thread = None
        self.outgoing = queue.Queue(maxsize=1024)
        self.sockets = {}
        self.peer = None
        self.peer_identity = None
        self.peer_name = None

    def start(self, address):
        self.thread = threading.Thread(target=self._run, args=(address,), daemon=True)
        self.thread.start()

    def stop(self):
        self.stopped.set()

    def wait(self, timeout):
        if self.thread is not None:
            self.thread.join(timeout)

    def confirm(self):
        self.confirmed.set()

    def provide_password(self, value):
        try:
            self.password_reply.put_nowait(value)
        except queue.Full:
            pass

    def send(self, message):
        if self.stopped.is_set():
            return False
        try:
            self.outgoing.put_nowait(encode(message, MAX_CONTROL))
        except queue.Full:
            self.stop()
            return False
        return True

    def _run(self, address):
        reason = "已断开"
        try:
            with ExitStack() as stack:
                try:
                    if self.host:
                        self._accept(stack, address)
                    else:
                        self._connect(stack, address)
                    if not self.stopped.is_set():
                        self.post(self, "connected", None)
                        self._control()
                finally:
                    self.stop()
                    for sock in self.sockets.values():
                        try:
                            sock.shutdown(socket.SHUT_RDWR)
                        except OSError:
                            pass
        except (OSError, ValueError, EOFError) as error:
            reason = str(error) or "连接已结束"
        finally:
            self.post(self, "closed", reason)

    def _identification(self):
        return {"name": self.name, "platform": self.platform, "device": self.identity}

    def _set_peer(self, message):
        device, name, platform = message.get("device"), message.get("name"), message.get("platform")
        if (not isinstance(device, str) or not re.fullmatch(r"[a-f0-9]{32}", device) or device == self.identity
                or not isinstance(name, str) or not 0 < len(name) <= 32 or not name.isprintable()
                or platform not in ("win", "mac")):
            raise ProtocolError("设备信息无效")
        if self.expected and device != self.expected:
            raise ProtocolError("对方设备已变化，请刷新列表后再连接")
        self.peer, self.peer_name, self.peer_identity = platform, name, device

    def _accept(self, stack, address):
        if self.stopped.is_set():
            return
        context, fingerprint = server_identity()
        listener = stack.enter_context(socket.socket(socket.AF_INET, socket.SOCK_STREAM))
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        else:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        listener.bind((address, self.port))
        listener.listen(4)
        listener.settimeout(0.25)
        self.post(self, "listening", listener.getsockname()[1])
        deadline = None
        secret = None
        while len(self.sockets) < len(CHANNELS) and not self.stopped.is_set():
            if deadline is not None and time.monotonic() >= deadline:
                raise ProtocolError("连接通道建立超时")
            try:
                raw, _address = listener.accept()
            except TimeoutError:
                continue
            is_control = not self.sockets
            try:
                with raw, ExitStack() as candidate:
                    raw.settimeout(3)
                    sock = candidate.enter_context(context.wrap_socket(raw, server_side=True))
                    hello = read_message(sock, MAX_CONTROL)
                    channel = hello.get("channel")
                    if (hello["type"] != "hello" or hello.get("version") != VERSION
                            or channel not in CHANNELS or channel in self.sockets):
                        continue
                    if is_control:
                        if channel != "control":
                            continue
                        self._set_peer(hello)
                        challenge = hex_bytes(hello.get("challenge"), 32)
                    elif (hello.get("device") != self.peer_identity
                          or not secrets.compare_digest(hex_bytes(hello.get("secret"), 32), secret)):
                        continue
                    self._add_socket(channel, sock)
                    stack.enter_context(candidate.pop_all())
            except (OSError, ValueError, EOFError):
                continue
            if is_control:
                secret = self._pair_host(sock, fingerprint, challenge)
                deadline = time.monotonic() + 12
            else:
                sock.sendall(encode({"type": "accepted"}, MAX_CONTROL))
        listener.close()

    def _connect(self, stack, address):
        address = str(ipaddress.IPv4Address(address))
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.minimum_version = ssl.TLSVersion.TLSv1_3
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
        fingerprint = secret = None
        for channel in CHANNELS:
            if self.stopped.is_set():
                return
            with socket.create_connection((address, self.port), timeout=4) as raw:
                sock = stack.enter_context(context.wrap_socket(raw, server_hostname=address))
            actual = hashlib.sha256(sock.getpeercert(binary_form=True)).digest()
            hello = {"type": "hello", "version": VERSION, "channel": channel, "device": self.identity}
            if channel == "control":
                fingerprint = actual
                challenge = secrets.token_bytes(32)
                hello.update(self._identification(), challenge=challenge.hex())
                self._add_socket(channel, sock)
                sock.sendall(encode(hello, MAX_CONTROL))
                secret = self._pair_guest(sock, fingerprint, challenge)
            else:
                if not secrets.compare_digest(actual, fingerprint):
                    raise ProtocolError("对方的连接身份不一致")
                hello["secret"] = secret.hex()
                sock.sendall(encode(hello, MAX_CONTROL))
                if read_message(sock, MAX_CONTROL)["type"] != "accepted":
                    raise ProtocolError("对方拒绝建立数据通道")
                self._add_socket(channel, sock)

    def _await(self, sock, deadline):
        while not self.stopped.is_set() and time.monotonic() < deadline:
            if sock.pending() or select.select([sock], [], [], 0.15)[0]:
                return read_message(sock, MAX_CONTROL)
        raise ProtocolError("连接确认已取消或超时")

    def _verify(self, sock, fingerprint, guest_challenge, host_challenge):
        # Bind the visible check to the certificate used for this TLS session
        # and to fresh random challenges from both participants.
        value = hashlib.sha256(b"ScreenLink device check v1" + fingerprint + guest_challenge + host_challenge)
        digits = value.hexdigest()[:16].upper()
        self.post(self, "verify", " ".join(digits[i:i + 4] for i in range(0, len(digits), 4)))
        deadline = time.monotonic() + 90
        sent = received = False
        while not self.stopped.is_set() and time.monotonic() < deadline:
            if not sent and self.confirmed.is_set():
                sock.sendall(encode({"type": "confirmed"}, MAX_CONTROL))
                sent = True
            if sent and received:
                return
            if not received and (sock.pending() or select.select([sock], [], [], 0.15)[0]):
                if read_message(sock, MAX_CONTROL)["type"] != "confirmed":
                    raise ProtocolError("对方未确认连接")
                received = True
            elif received and not sent:
                self.stopped.wait(0.15)
        raise ProtocolError("连接确认已取消或超时")

    def _pair_host(self, sock, fingerprint, guest_challenge):
        host_challenge = secrets.token_bytes(32)
        response = {"type": "verify", "challenge": host_challenge.hex(), **self._identification()}
        sock.sendall(encode(response, MAX_CONTROL))
        self._verify(sock, fingerprint, guest_challenge, host_challenge)
        if self.password is not None:
            sock.sendall(encode({"type": "password-required"}, MAX_CONTROL))
            message = self._await(sock, time.monotonic() + 60)
            value = message.get("password")
            if (message["type"] != "password" or not isinstance(value, str) or len(value) > 128
                    or not self.password.matches(value)):
                sock.sendall(encode({"type": "password-rejected"}, MAX_CONTROL))
                raise ProtocolError("对方输入的连接密码不正确")
        secret = secrets.token_bytes(32)
        sock.sendall(encode({"type": "paired", "secret": secret.hex()}, MAX_CONTROL))
        return secret

    def _pair_guest(self, sock, fingerprint, guest_challenge):
        response = self._await(sock, time.monotonic() + 8)
        if response["type"] != "verify":
            raise ProtocolError("对方不支持当前配对方式")
        self._set_peer(response)
        host_challenge = hex_bytes(response.get("challenge"), 32)
        self._verify(sock, fingerprint, guest_challenge, host_challenge)
        deadline = time.monotonic() + 65
        response = self._await(sock, deadline)
        if response["type"] == "password-required":
            self.post(self, "password-required", None)
            while not self.stopped.is_set() and time.monotonic() < deadline:
                try:
                    value = self.password_reply.get(timeout=0.15)
                except queue.Empty:
                    continue
                sock.sendall(encode({"type": "password", "password": value}, MAX_CONTROL))
                response = self._await(sock, deadline)
                break
        if response["type"] == "password-rejected":
            raise ProtocolError("连接密码不正确")
        if response["type"] != "paired":
            raise ProtocolError("配对尚未完成")
        return hex_bytes(response.get("secret"), 32)

    def _add_socket(self, channel, sock):
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.settimeout(12)
        self.sockets[channel] = sock

    def clipboard_sockets(self):
        to_host = self.sockets["to-host"]
        to_guest = self.sockets["to-guest"]
        return (to_guest, to_host) if self.host else (to_host, to_guest)

    def _control(self):
        sock = self.sockets["control"]
        sock.setblocking(False)
        incoming = bytearray()
        pending = bytearray()
        seen = sent = time.monotonic()
        while not self.stopped.is_set():
            now = time.monotonic()
            if now - seen > 5:
                raise TimeoutError("连接超时，已收回本机控制")
            while len(pending) < 32768:
                try:
                    pending.extend(self.outgoing.get_nowait())
                except queue.Empty:
                    break
            if now - sent >= 1 and not pending:
                pending.extend(encode({"type": "ping"}, MAX_CONTROL))
            buffered = sock.pending()
            readers, writers, _ = select.select([sock], [sock] if pending else [], [], 0 if buffered else 0.008)
            if writers:
                try:
                    count = sock.send(pending)
                    del pending[:count]
                    sent = now
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                    pass
            if readers or buffered:
                try:
                    chunk = sock.recv(32768)
                except (ssl.SSLWantReadError, ssl.SSLWantWriteError):
                    continue
                if not chunk:
                    raise EOFError("对方已断开")
                seen = now
                incoming.extend(chunk)
                while len(incoming) >= HEADER.size:
                    size, = HEADER.unpack_from(incoming)
                    if not 0 < size <= MAX_CONTROL:
                        raise ProtocolError("控制消息长度无效")
                    end = HEADER.size + size
                    if len(incoming) < end:
                        break
                    message = decode(incoming[HEADER.size:end])
                    del incoming[:end]
                    if message["type"] != "ping":
                        self.post(self, "control", message)
