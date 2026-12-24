"""
test_chat.py -- kiểm thử chức năng. Mỗi bài test có kết quả đúng biết trước.

Chạy:  python -m unittest -v test_chat

Mỗi nhóm test tự bật một server thật ở cổng trống, với file tài khoản tạm.
Không đụng tới server đang chạy hay users.json của bạn.
"""
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

from accounts import Accounts
from packet import (CHAT, DEAD_AFTER, ERROR, KICK, LIST, LOGIN, MAX_TEXT, MSG, NOTICE, OK,
                    PING, PM, PONG, PRIVATE, REGISTER, USERS, WELCOME, PacketReader, pack,
                    unpack)

HERE = os.path.dirname(os.path.abspath(__file__))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """Một server thật chạy ở tiến trình khác."""

    def __init__(self, names=()):
        self.dir = tempfile.mkdtemp()
        self.accounts = os.path.join(self.dir, "users.json")
        self.port = free_port()
        self.log_path = os.path.join(self.dir, "server.log")
        users = Accounts(self.accounts)
        for name in names:                      # người đầu tiên là admin
            users.add(name, "mk_" + name, n=2)  # n nhỏ cho test chạy nhanh
        if names:
            users.save()
        self.start()

    def start(self):
        self.log_file = open(self.log_path, "a", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "server.py"), "--host", "127.0.0.1",
             "--port", str(self.port), "--accounts", self.accounts],
            stdout=self.log_file, stderr=subprocess.STDOUT)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), timeout=1).close()
                return
            except OSError:
                time.sleep(0.05)
        raise RuntimeError("server không khởi động được:\n" + self.log())

    def stop(self):
        self.process.kill()
        self.process.wait()
        self.log_file.close()

    def log(self):
        with open(self.log_path, encoding="utf-8") as f:
            return f.read()


class Peer:
    """Client tối giản dùng để test: gửi gói nào, nhận gói nào đều thấy rõ."""

    def __init__(self, server, name=None):
        self.sock = socket.create_connection(("127.0.0.1", server.port))
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.reader = PacketReader()
        if name:
            reply = self.ask(LOGIN, name, "mk_" + name)
            assert reply[0] == WELCOME, reply

    def send(self, *packet):
        self.sock.sendall(pack(*packet))

    def recv(self, timeout=5):
        """Gói kế tiếp; None nếu hết giờ; "CLOSED" nếu server đóng kết nối."""
        self.sock.settimeout(timeout)
        while (packet := self.reader.next_packet()) is None:
            try:
                data = self.sock.recv(65536)
            except socket.timeout:
                return None
            except ConnectionError:
                return "CLOSED"
            if data == b"":
                return "CLOSED"
            self.reader.feed(data)
        return packet

    def ask(self, *packet):
        self.send(*packet)
        return self.recv()

    def error(self, *packet):
        """Gửi gói và trả về mã lỗi server báo lại."""
        reply = self.ask(*packet)
        assert reply[0] == ERROR, reply
        return reply[1][0]

    def close(self):
        self.sock.close()


class TestPacket(unittest.TestCase):
    """Giao thức, không cần mạng."""

    def test_byte_layout(self):
        # 13 = 1 byte loại + (2+2) + (2+6); "chào" dài 5 byte vì "à" tốn 2 byte
        self.assertEqual(pack(PM, "an", "chào!"),
                         b"\x00\x0d\x04" + b"\x00\x02an" + b"\x00\x06ch\xc3\xa0o!")

    def test_split_and_glued(self):
        data = pack(MSG, "một") + pack(LIST) + pack(PM, "an", "")
        for size in range(1, len(data) + 1):            # cắt theo mọi cỡ mảnh
            reader, packets = PacketReader(), []
            for i in range(0, len(data), size):
                reader.feed(data[i:i + size])
                while (packet := reader.next_packet()) is not None:
                    packets.append(packet)
            self.assertEqual(packets, [(MSG, ["một"]), (LIST, []), (PM, ["an", ""])])

    def test_malformed(self):
        for body in (b"", b"\x03\x00", b"\x03\x00\xffa", b"\x03\x00\x02\xff\xfe"):
            with self.assertRaises(ValueError):
                unpack(body)

    def test_too_long(self):
        for fields in (["x" * 65536], ["x" * 40000, "x" * 40000]):
            with self.assertRaises(ValueError):
                pack(MSG, *fields)


class ServerCase(unittest.TestCase):
    NAMES = ("sep", "an", "binh")

    def setUp(self):
        self.server = Server(self.NAMES)
        self.peers = []

    def tearDown(self):
        for peer in self.peers:
            peer.close()
        self.server.stop()
        self.assertNotIn("Traceback", self.server.log())

    def peer(self, name=None):
        peer = Peer(self.server, name)
        self.peers.append(peer)
        return peer

    def room(self):
        """sep (admin), an, binh đều đã vào phòng."""
        sep = self.peer("sep")
        an = self.peer("an")
        self.assertEqual(sep.recv(), (NOTICE, ["an đã vào phòng"]))
        binh = self.peer("binh")
        for p in (sep, an):
            self.assertEqual(p.recv(), (NOTICE, ["binh đã vào phòng"]))
        return sep, an, binh


class TestAccount(ServerCase):
    def test_register_login(self):
        p = self.peer()
        self.assertEqual(p.ask(REGISTER, "Đạt", "mật khẩu")[0], OK)
        self.assertEqual(p.error(REGISTER, "Đạt", "khac1"), "NAME_TAKEN")
        self.assertEqual(p.error(LOGIN, "Đạt", "sai1"), "BAD_LOGIN")
        self.assertEqual(p.error(LOGIN, "khong_co", "sai1"), "BAD_LOGIN")
        self.assertEqual(p.ask(LOGIN, "Đạt", "mật khẩu"), (WELCOME, ["Đạt", "user"]))
        self.assertEqual(p.error(LOGIN, "Đạt", "mật khẩu"), "ALREADY_LOGGED_IN")

    def test_bad_names(self):
        p = self.peer()
        for name in ("", "có cách", "x" * 33, "a\nb", "*"):
            self.assertEqual(p.error(REGISTER, name, "1234"), "BAD_NAME")
        self.assertEqual(p.error(REGISTER, "ngan", "123"), "BAD_PASSWORD")

    def test_first_account_is_admin_and_password_is_hashed(self):
        server = Server()
        try:
            p = Peer(server)
            p.ask(REGISTER, "dau", "bimat1")
            p.ask(REGISTER, "sau", "bimat2")
            self.assertEqual(p.ask(LOGIN, "dau", "bimat1"), (WELCOME, ["dau", "admin"]))
            p.close()
            with open(server.accounts, encoding="utf-8") as f:
                text = f.read()
            self.assertNotIn("bimat", text)
            self.assertEqual(json.loads(text)["sau"]["role"], "user")
            server.stop()                   # tài khoản còn nguyên sau khi chạy lại server
            server.start()
            p = Peer(server)
            self.assertEqual(p.ask(LOGIN, "sau", "bimat2"), (WELCOME, ["sau", "user"]))
            p.close()
        finally:
            server.stop()

    def test_login_elsewhere_replaces_old_session(self):
        sep, an, _ = self.room()
        an2 = self.peer("an")
        self.assertEqual(an.recv()[1][0], "REPLACED")
        self.assertEqual(an.recv(), "CLOSED")
        self.assertEqual(sep.ask(LIST), (USERS, ["an", "binh", "sep"]))
        an2.send(MSG, "vẫn chat được")
        self.assertEqual(sep.recv(), (CHAT, ["an", "vẫn chat được"]))


class TestPermission(ServerCase):
    def test_guest(self):
        p = self.peer()
        for packet in ((MSG, "hi"), (PM, "an", "hi"), (LIST,), (KICK, "an")):
            self.assertEqual(p.error(*packet), "NOT_LOGGED_IN")
        self.assertEqual(p.ask(PING), (PONG, []))

    def test_user_cannot_kick(self):
        _, an, binh = self.room()
        self.assertEqual(an.error(KICK, "binh"), "NO_PERMISSION")
        self.assertEqual(binh.ask(PING), (PONG, []))        # binh vẫn còn kết nối

    def test_admin_kick(self):
        sep, an, binh = self.room()
        self.assertEqual(sep.ask(KICK, "binh"), (NOTICE, ["binh bị sep đưa ra khỏi phòng"]))
        self.assertEqual(binh.recv()[1][0], "KICKED")
        self.assertEqual(binh.recv(), "CLOSED")
        self.assertEqual(an.recv()[0], NOTICE)
        self.assertEqual(sep.ask(LIST), (USERS, ["an", "sep"]))
        self.assertEqual(sep.error(KICK, "binh"), "USER_OFFLINE")
        self.assertEqual(sep.error(KICK, "sep"), "BAD_REQUEST")


class TestChat(ServerCase):
    def test_group(self):
        sep, an, binh = self.room()
        guest = self.peer()
        an.send(MSG, "chào cả nhà")
        self.assertEqual(sep.recv(), (CHAT, ["an", "chào cả nhà"]))
        self.assertEqual(binh.recv(), (CHAT, ["an", "chào cả nhà"]))
        self.assertIsNone(an.recv(0.3))         # người gửi không nhận lại
        self.assertIsNone(guest.recv(0.3))      # khách chưa đăng nhập không đọc được

    def test_private(self):
        sep, an, binh = self.room()
        self.assertEqual(an.ask(PM, "binh", "bí mật")[0], OK)
        self.assertEqual(binh.recv(), (PRIVATE, ["an", "bí mật"]))
        self.assertIsNone(sep.recv(0.3))        # người khác không nhận được
        self.assertEqual(an.error(PM, "khong_co", "hi"), "USER_OFFLINE")

    def test_text_limits(self):
        _, an, binh = self.room()
        an.send(MSG, "x" * MAX_TEXT)
        self.assertEqual(binh.recv(), (CHAT, ["an", "x" * MAX_TEXT]))
        for text in ("x" * (MAX_TEXT + 1), "", "  ", "a\n[sep] giả mạo"):
            self.assertEqual(an.error(MSG, text), "BAD_TEXT")

    def test_framing_over_tcp(self):
        _, an, binh = self.room()
        for byte in pack(MSG, "cắt đôi"):       # mỗi lần gửi đúng 1 byte
            an.sock.sendall(bytes([byte]))
            time.sleep(0.002)
        self.assertEqual(binh.recv(), (CHAT, ["an", "cắt đôi"]))
        an.sock.sendall(b"".join(pack(MSG, f"tin {i}") for i in range(300)))    # dính 300 tin
        self.assertEqual([binh.recv()[1][1] for _ in range(300)],
                         [f"tin {i}" for i in range(300)])

    def test_bad_requests(self):
        an = self.peer("an")
        self.assertEqual(an.error(99), "BAD_REQUEST")
        self.assertEqual(an.error(PM, "binh"), "BAD_REQUEST")
        an.sock.sendall(b"\x00\x04\x03\x00\xffa")           # trường dài hơn gói
        self.assertEqual(an.recv(), "CLOSED")


class TestDisconnect(ServerCase):
    def test_fin_and_rst(self):
        sep, an, binh = self.room()
        an.close()                                          # FIN
        self.assertEqual(sep.recv(), (NOTICE, ["an đã rời phòng"]))
        linger = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
        binh.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
        binh.close()                                        # RST
        self.assertEqual(sep.recv(), (NOTICE, ["binh đã rời phòng"]))
        self.assertEqual(sep.ask(LIST), (USERS, ["sep"]))

    def test_silent_client_is_dropped(self):
        silent = self.peer("an")                            # không gửi PING
        start = time.monotonic()
        self.assertEqual(silent.recv(DEAD_AFTER + 3), "CLOSED")
        self.assertAlmostEqual(time.monotonic() - start, DEAD_AFTER, delta=1.5)

    def test_slow_reader_does_not_block_others(self):
        sep, an, binh = self.room()                         # binh không bao giờ đọc
        data = pack(MSG, "x" * MAX_TEXT)
        slowest, dropped = 0, False
        for _ in range(20000):
            start = time.monotonic()
            an.sock.sendall(data)
            sep.send(PING)                                  # sep và binh vẫn "sống"
            waiting = {CHAT, PONG}
            while waiting:
                packet = sep.recv()
                self.assertIn(packet[0], (CHAT, PONG, NOTICE))
                waiting.discard(packet[0])
                dropped = dropped or packet == (NOTICE, ["binh đã rời phòng"])
            slowest = max(slowest, time.monotonic() - start)
            if dropped:
                break
            try:
                binh.send(PING)
            except ConnectionError:
                pass                                        # vừa bị server ngắt
        self.assertTrue(dropped)
        self.assertIn("nhận quá chậm", self.server.log())
        self.assertLess(slowest, 1)                         # sep không phải chờ vì binh

    def test_100_clients_and_no_leak(self):
        names = [f"u{i}" for i in range(100)]
        users = Accounts(self.server.accounts)
        for name in names:
            users.add(name, "mk_" + name, n=2)
        users.save()
        self.server.stop()
        self.server.start()

        def open_files():
            return len(os.listdir(f"/proc/{self.server.process.pid}/fd"))

        linux = sys.platform == "linux"
        time.sleep(0.3)
        before = open_files() if linux else 0
        peers = [Peer(self.server, name) for name in names]
        peers[0].send(MSG, "đông quá")
        for p in peers[1:]:
            while (packet := p.recv())[0] == NOTICE:
                pass
            self.assertEqual(packet, (CHAT, ["u0", "đông quá"]))
        for p in peers:
            p.close()
        time.sleep(1)
        if linux:
            self.assertEqual(open_files(), before)          # không rò file descriptor
        self.assertIn("còn 0 kết nối", self.server.log())


class TestClientProgram(unittest.TestCase):
    """Chạy client.py thật, gõ lệnh như người dùng."""

    def setUp(self):
        self.server = Server(("sep", "an"))
        self.running = []

    def tearDown(self):
        for process, _ in self.running:
            process.kill()
            process.wait()
            process.stdin.close()
        self.server.stop()
        self.assertNotIn("Traceback", self.server.log())
        for _, path in self.running:
            self.assertNotIn("Traceback", self.read(path))

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def client(self):
        path = os.path.join(self.server.dir, f"client{len(self.running)}.log")
        with open(path, "w") as out:
            process = subprocess.Popen(
                [sys.executable, os.path.join(HERE, "client.py"), "127.0.0.1",
                 "--port", str(self.server.port)],
                stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT,
                env=dict(os.environ, PYTHONIOENCODING="utf-8"))
        self.running.append((process, path))
        self.expect(path, "đã kết nối")
        return process, path

    def type(self, process, line):
        process.stdin.write((line + "\n").encode("utf-8"))
        process.stdin.flush()

    def expect(self, path, text, timeout=10, times=1):
        end = time.monotonic() + timeout
        while self.read(path).count(text) < times:
            self.assertLess(time.monotonic(), end, f"không thấy {text!r}:\n{self.read(path)}")
            time.sleep(0.05)

    def test_all_commands(self):
        sep, sep_out = self.client()
        an, an_out = self.client()
        self.type(an, "chưa đăng nhập")
        self.expect(an_out, "LỖI NOT_LOGGED_IN")
        self.type(sep, "/login sep mk_sep")
        self.expect(sep_out, "vai trò: admin")
        self.type(an, "/login an mk_an")
        self.expect(an_out, "vai trò: user")
        self.type(an, "chào nhóm")
        self.expect(sep_out, "[an] chào nhóm")
        self.type(sep, "/pm an chỉ mình bạn thấy")
        self.expect(an_out, "[sep -> riêng bạn] chỉ mình bạn thấy")
        self.type(an, "/list")
        self.expect(an_out, "Đang online (2): an, sep")
        self.type(an, "/pm sep")
        self.expect(an_out, "sai lệnh")
        self.type(sep, "/kick an")
        self.expect(an_out, "LỖI KICKED")
        self.expect(an_out, "đã kết nối", times=2)          # nối lại nhưng không tự đăng nhập
        self.type(an, "/list")
        self.expect(an_out, "LỖI NOT_LOGGED_IN", times=2)
        self.type(sep, "/quit")
        self.assertEqual(sep.wait(5), 0)

    def test_reconnect_after_server_restart(self):
        sep, sep_out = self.client()
        an, an_out = self.client()
        self.type(sep, "/login sep mk_sep")
        self.expect(sep_out, "xin chào sep")
        self.type(an, "/login an mk_an")
        self.expect(an_out, "xin chào an")

        self.server.stop()
        self.expect(an_out, "mất kết nối")
        self.type(an, "tin gửi lúc đứt")
        self.expect(an_out, "chưa gửi được")
        self.server.start()
        self.expect(sep_out, "xin chào sep", times=2)       # tự đăng nhập lại
        self.expect(an_out, "xin chào an", times=2)
        self.type(an, "tôi quay lại rồi")
        self.expect(sep_out, "[an] tôi quay lại rồi")


if __name__ == "__main__":
    unittest.main()
