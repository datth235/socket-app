"""
test_chat.py -- kiểm thử chức năng. Mỗi bài test có kết quả đúng biết trước.

Chạy:  python -m unittest -v test_chat

Mỗi nhóm test tự bật một server thật ở cổng trống, với file tài khoản tạm.
Không đụng tới server đang chạy hay users.json, groups.json của bạn.
"""
import os
import re
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

from accounts import Accounts
from groups import Groups
from packet import (ADD, CHAT, CREATE, DEAD_AFTER, DELETE, ERROR, GROUP, GROUPS, KICK, LEAVE,
                    LIST, LOGIN, MAX_TEXT, MSG, NOTICE, OK, PING, PM, PONG, PRIVATE, REGISTER, USERS,
                    WELCOME, PacketReader, pack, unpack)
from server import COMMANDS, TYPE_NAMES

HERE = os.path.dirname(os.path.abspath(__file__))


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Server:
    """Một server thật chạy ở tiến trình khác."""

    def __init__(self, names=(), options=()):
        self.options = options                  # tham số thêm khi chạy server.py
        self.dir = tempfile.mkdtemp()
        self.accounts = os.path.join(self.dir, "users.json")
        self.port = free_port()
        self.log_path = os.path.join(self.dir, "server.log")
        users = Accounts(self.accounts)
        for name in names:
            users.add(name, "mk_" + name, n=2)  # n nhỏ cho test chạy nhanh
        users.save()
        self.start()

    def start(self):
        self.log_file = open(self.log_path, "a", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "server.py"), "--host", "127.0.0.1",
             "--port", str(self.port), "--data", self.dir, *self.options],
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
    NAMES = ("sep", "an", "binh", "chi")
    OPTIONS = ()

    def setUp(self):
        self.server = Server(self.NAMES, self.OPTIONS)
        self.peers = []

    def tearDown(self):
        for peer in self.peers:
            peer.close()
        self.server.stop()
        self.assertNotIn("Traceback", self.server.log())

    def peer(self, name=None):
        """Thêm một client. Những người đang online nhận được thông báo "đã online"."""
        peer = Peer(self.server, name)
        if name:
            for other in self.peers:
                self.assertEqual(other.recv(), (NOTICE, [f"{name} đã online"]))
        self.peers.append(peer)
        return peer

    def team(self):
        """sep tạo nhóm "doan" rồi thêm an, binh. chi online nhưng ở ngoài nhóm."""
        people = sep, an, binh, chi = [self.peer(name) for name in self.NAMES]
        self.assertEqual(sep.ask(CREATE, "doan")[0], OK)
        sep.send(ADD, "doan", "an")
        sep.send(ADD, "doan", "binh")
        for p, count in ((sep, 2), (an, 2), (binh, 1)):
            for _ in range(count):
                self.assertEqual(p.recv()[0], NOTICE)
        return people

    def assert_silent(self, *people):
        """Không nhận được gì trước câu trả lời PONG."""
        for p in people:
            self.assertEqual(p.ask(PING), (PONG, []))


class TestAccount(ServerCase):
    def test_register_login(self):
        p = self.peer()
        self.assertEqual(p.ask(REGISTER, "Đạt", "mật khẩu")[0], OK)
        self.assertEqual(p.error(REGISTER, "Đạt", "khac1"), "NAME_TAKEN")
        self.assertEqual(p.error(LOGIN, "Đạt", "sai1"), "BAD_LOGIN")
        self.assertEqual(p.error(LOGIN, "khong_co", "sai1"), "BAD_LOGIN")
        self.assertEqual(p.ask(LOGIN, "Đạt", "mật khẩu"), (WELCOME, ["Đạt"]))
        self.assertEqual(p.error(LOGIN, "Đạt", "mật khẩu"), "ALREADY_LOGGED_IN")

    def test_bad_names(self):
        p = self.peer()
        for name in ("", "có cách", "x" * 33, "a\nb", "*"):
            self.assertEqual(p.error(REGISTER, name, "1234"), "BAD_NAME")
        self.assertEqual(p.error(REGISTER, "ngan", "123"), "BAD_PASSWORD")

    def test_password_is_hashed(self):
        self.peer().ask(REGISTER, "moi", "bimat")
        with open(self.server.accounts, encoding="utf-8") as f:
            text = f.read()
        self.assertIn("moi", text)
        self.assertNotIn("bimat", text)

    def test_everyone_sees_everyone(self):
        an = self.peer("an")
        self.peer("binh")
        self.assertEqual(an.ask(LIST), (USERS, ["an", "online", "binh", "online",
                                                "chi", "offline", "sep", "offline"]))

    def test_login_elsewhere_replaces_old_session(self):
        sep = self.peer("sep")
        an = self.peer("an")
        an2 = Peer(self.server, "an")
        self.peers.append(an2)
        self.assertEqual(an.recv()[1][0], "REPLACED")
        self.assertEqual(an.recv(), "CLOSED")
        self.assertEqual(an2.ask(PM, "sep", "vẫn chat được")[0], OK)
        # không có thông báo online/offline thừa nào chen vào
        self.assertEqual(sep.recv(), (PRIVATE, ["an", "vẫn chat được"]))


class TestPermission(ServerCase):
    def test_guest(self):
        self.team()
        guest = self.peer()
        for packet in ((LIST,), (PM, "an", "hi"), (MSG, "doan", "hi"), (GROUPS,), (CREATE, "x"),
                       (ADD, "doan", "chi"), (KICK, "doan", "an"), (LEAVE, "doan"),
                       (DELETE, "doan")):
            self.assertEqual(guest.error(*packet), "NOT_LOGGED_IN")
        self.assertEqual(guest.ask(PING), (PONG, []))

    def test_outsider(self):
        sep, an, binh, chi = self.team()
        for packet in ((MSG, "doan", "hi"), (ADD, "doan", "chi"), (KICK, "doan", "an"),
                       (LEAVE, "doan"), (DELETE, "doan"), (MSG, "khong_co", "hi"),
                       (DELETE, "khong_co")):
            self.assertEqual(chi.error(*packet), "NOT_MEMBER")
        self.assert_silent(sep, an, binh)

    def test_member_is_not_admin(self):
        sep, an, binh, chi = self.team()
        self.assertEqual(an.error(ADD, "doan", "chi"), "NO_PERMISSION")
        self.assertEqual(an.error(KICK, "doan", "binh"), "NO_PERMISSION")
        self.assertEqual(an.error(DELETE, "doan"), "NO_PERMISSION")
        self.assert_silent(sep, binh, chi)
        an.send(MSG, "doan", "nhóm vẫn còn")
        self.assertEqual(sep.recv(), (CHAT, ["doan", "an", "nhóm vẫn còn"]))

    def test_admin_only_in_own_group(self):
        """Ai tạo nhóm thì là admin nhóm đó, không có quyền gì ở nhóm khác."""
        sep, an, _, _ = self.team()
        self.assertEqual(an.ask(CREATE, "nhom_an")[0], OK)
        an.send(ADD, "nhom_an", "sep")
        self.assertEqual(sep.recv(), (NOTICE, ["[nhom_an] an đã thêm sep"]))
        an.recv()
        self.assertEqual(sep.error(KICK, "nhom_an", "an"), "NO_PERMISSION")
        self.assertEqual(an.error(KICK, "doan", "sep"), "NO_PERMISSION")
        an.send(GROUPS)
        self.assertEqual(an.recv(), (GROUP, ["doan", "sep", "sep, an, binh"]))
        self.assertEqual(an.recv(), (GROUP, ["nhom_an", "an", "an, sep"]))
        self.assertEqual(an.recv()[0], OK)


class TestGroup(ServerCase):
    def test_create_and_add_errors(self):
        sep, _, _, chi = self.team()
        self.assertEqual(chi.error(CREATE, "doan"), "NAME_TAKEN")
        self.assertEqual(chi.error(CREATE, "có cách"), "BAD_NAME")
        self.assertEqual(sep.error(ADD, "doan", "an"), "ALREADY_MEMBER")
        self.assertEqual(sep.error(ADD, "doan", "khong_co"), "NO_USER")
        self.assertEqual(sep.error(KICK, "doan", "chi"), "NO_USER")
        self.assertEqual(sep.error(KICK, "doan", "sep"), "BAD_REQUEST")

    def test_kick(self):
        sep, an, binh, _ = self.team()
        sep.send(KICK, "doan", "binh")
        for p in (sep, an, binh):                           # người bị đuổi cũng được báo
            self.assertEqual(p.recv(), (NOTICE, ["[doan] sep đã đưa binh ra khỏi nhóm"]))
        sep.send(MSG, "doan", "còn hai người")
        self.assertEqual(an.recv(), (CHAT, ["doan", "sep", "còn hai người"]))
        self.assert_silent(binh)                            # vẫn online nhưng không nhận tin nhóm
        self.assertEqual(binh.error(MSG, "doan", "hi"), "NOT_MEMBER")

    def test_admin_leaves(self):
        sep, an, binh, _ = self.team()
        sep.send(LEAVE, "doan")
        sep.recv()
        for p in (an, binh):
            self.assertEqual(p.recv(), (NOTICE, ["[doan] sep đã rời nhóm"]))
            self.assertEqual(p.recv(), (NOTICE, ["[doan] an là admin mới"]))
        an.send(KICK, "doan", "binh")                       # an giờ có quyền admin
        self.assertEqual(an.recv()[0], NOTICE)
        an.send(LEAVE, "doan")                              # người cuối cùng rời đi
        an.recv()
        self.assertEqual(sep.ask(CREATE, "doan")[0], OK)    # nhóm đã bị xóa, tên dùng lại được

    def test_delete(self):
        sep, an, binh, chi = self.team()
        self.assertEqual(sep.ask(CREATE, "khac")[0], OK)
        sep.send(DELETE, "doan")
        for p in (sep, an, binh):
            self.assertEqual(p.recv(), (NOTICE, ["[doan] sep đã xóa nhóm"]))
        self.assert_silent(chi)                             # người ngoài nhóm không bị làm phiền
        for p in (sep, an):
            self.assertEqual(p.error(MSG, "doan", "hi"), "NOT_MEMBER")
        self.assertEqual(sep.error(DELETE, "doan"), "NOT_MEMBER")       # xóa lần hai
        sep.send(GROUPS)
        self.assertEqual(sep.recv(), (GROUP, ["khac", "sep", "sep"]))   # nhóm khác còn nguyên
        self.assertEqual(sep.recv()[0], OK)
        with open(os.path.join(self.server.dir, "groups.json"), encoding="utf-8") as f:
            self.assertNotIn("doan", f.read())              # đã xóa cả trong file
        self.assertEqual(chi.ask(CREATE, "doan")[0], OK)    # tên dùng lại được

    def test_groups_survive_restart(self):
        self.team()
        for p in self.peers:
            p.close()
        self.peers.clear()
        self.server.stop()
        self.server.start()
        sep, binh = self.peer("sep"), self.peer("binh")
        sep.recv()
        binh.send(MSG, "doan", "nhóm vẫn còn")
        self.assertEqual(sep.recv(), (CHAT, ["doan", "binh", "nhóm vẫn còn"]))


class TestChat(ServerCase):
    def test_group_message(self):
        sep, an, binh, chi = self.team()
        an.send(MSG, "doan", "chào cả nhóm")
        for p in (sep, binh):
            self.assertEqual(p.recv(), (CHAT, ["doan", "an", "chào cả nhóm"]))
        self.assert_silent(an, chi)             # người gửi và người ngoài nhóm không nhận

    def test_private(self):
        sep, an, binh, chi = self.team()
        self.assertEqual(chi.ask(PM, "binh", "bí mật")[0], OK)      # không cần chung nhóm
        self.assertEqual(binh.recv(), (PRIVATE, ["chi", "bí mật"]))
        self.assert_silent(sep, an)
        self.assertEqual(an.error(PM, "khong_co", "hi"), "NO_USER")
        chi.close()
        self.assertEqual(an.recv(), (NOTICE, ["chi đã offline"]))
        self.assertEqual(an.error(PM, "chi", "hi"), "USER_OFFLINE")

    def test_text_limits(self):
        _, an, binh, _ = self.team()
        an.send(MSG, "doan", "x" * MAX_TEXT)
        self.assertEqual(binh.recv(), (CHAT, ["doan", "an", "x" * MAX_TEXT]))
        for text in ("x" * (MAX_TEXT + 1), "", "  ", "a\n[doan] sep: giả mạo"):
            self.assertEqual(an.error(MSG, "doan", text), "BAD_TEXT")
            self.assertEqual(an.error(PM, "binh", text), "BAD_TEXT")

    def test_framing_over_tcp(self):
        _, an, binh, _ = self.team()
        for byte in pack(MSG, "doan", "cắt đôi"):           # mỗi lần gửi đúng 1 byte
            an.sock.sendall(bytes([byte]))
            time.sleep(0.002)
        self.assertEqual(binh.recv(), (CHAT, ["doan", "an", "cắt đôi"]))
        an.sock.sendall(b"".join(pack(MSG, "doan", f"tin {i}") for i in range(300)))
        self.assertEqual([binh.recv()[1][2] for _ in range(300)],
                         [f"tin {i}" for i in range(300)])

    def test_bad_requests(self):
        an = self.peer("an")
        self.assertEqual(an.error(99), "BAD_REQUEST")
        self.assertEqual(an.error(PM, "binh"), "BAD_REQUEST")
        an.sock.sendall(b"\x00\x04\x03\x00\xffa")           # trường dài hơn gói
        self.assertEqual(an.recv(), "CLOSED")


class TestDisconnect(ServerCase):
    def test_fin_and_rst(self):
        sep, an, binh, chi = self.team()
        an.close()                                          # FIN
        self.assertEqual(sep.recv(), (NOTICE, ["an đã offline"]))
        linger = struct.pack("hh" if os.name == "nt" else "ii", 1, 0)
        binh.sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, linger)
        binh.close()                                        # RST
        self.assertEqual(sep.recv(), (NOTICE, ["binh đã offline"]))
        self.assertEqual(sep.ask(LIST), (USERS, ["an", "offline", "binh", "offline",
                                                 "chi", "online", "sep", "online"]))

    def test_silent_client_is_dropped(self):
        silent = self.peer("an")                            # không gửi PING
        start = time.monotonic()
        self.assertEqual(silent.recv(DEAD_AFTER + 3), "CLOSED")
        self.assertAlmostEqual(time.monotonic() - start, DEAD_AFTER, delta=1.5)

    def test_slow_reader_does_not_block_others(self):
        sep, an, binh, chi = self.team()                    # binh không bao giờ đọc
        chi.close()
        self.assertEqual(sep.recv()[0], NOTICE)
        data = pack(MSG, "doan", "x" * MAX_TEXT)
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
                dropped = dropped or packet == (NOTICE, ["binh đã offline"])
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
        self.server.stop()
        users = Accounts(self.server.accounts)
        for name in names:
            users.add(name, "mk_" + name, n=2)
        users.save()
        everyone = Groups(os.path.join(self.server.dir, "groups.json"))
        everyone.groups["dong"] = {"admin": "u0", "members": names}
        everyone.save()
        self.server.start()

        def open_files():
            return len(os.listdir(f"/proc/{self.server.process.pid}/fd"))

        linux = sys.platform == "linux"
        time.sleep(0.3)
        before = open_files() if linux else 0
        peers = [Peer(self.server, name) for name in names]
        peers[0].send(MSG, "dong", "đông quá")
        for p in peers[1:]:
            while (packet := p.recv())[0] == NOTICE:
                pass
            self.assertEqual(packet, (CHAT, ["dong", "u0", "đông quá"]))
        for p in peers:
            p.close()
        time.sleep(1)
        if linux:
            self.assertEqual(open_files(), before)          # không rò file descriptor
        self.assertIn("còn 0 kết nối", self.server.log())


class TestTrace(ServerCase):
    """Chế độ --trace: log phải cho thấy đúng socket nào nhận, socket nào gửi."""
    OPTIONS = ("--trace",)

    def expect(self, text):
        """Chờ text xuất hiện trong log (server có thể ghi log sau khi đã gửi tin)."""
        end = time.monotonic() + 5
        while text not in self.server.log():
            self.assertLess(time.monotonic(), end, f"không thấy {text!r}:\n{self.server.log()}")
            time.sleep(0.02)

    def number(self, name):
        """Số hiệu socket hiện tại của một người, đọc từ dòng [LOGIN]."""
        return re.findall(rf"\[LOGIN\]  socket #(\d+) là của {name}\n", self.server.log())[-1]

    def test_every_command_has_a_name(self):
        self.assertEqual(set(COMMANDS) - set(TYPE_NAMES), set())

    def test_private(self):
        an, binh = self.peer("an"), self.peer("binh")
        a, b = self.number("an"), self.number("binh")
        self.assertNotEqual(a, b)
        size = len(pack(PM, "binh", "bimat"))
        an.ask(PM, "binh", "bimat")
        self.assertEqual(binh.recv(), (PRIVATE, ["an", "bimat"]))
        self.expect(f"[RECV]   socket #{a} (an): {size} byte")
        self.expect("[UNPACK] tách được 1 gói PM, 2 trường")
        self.expect(f"[ROUTE]  PRIVATE: dùng socket #{b} (binh)\n")
        self.expect(f"[SEND]   socket #{b} (binh): {len(pack(PRIVATE, 'an', 'bimat'))} byte\n")
        self.assertEqual(an.error(PM, "chi", "bimat"), "USER_OFFLINE")
        self.expect("[ROUTE]  PRIVATE: không có socket nào để gửi; đang offline: chi\n")
        self.assertNotIn("bimat", self.server.log())        # không lộ nội dung
        self.assertNotIn("mk_", self.server.log())          # không lộ mật khẩu

    def test_group(self):
        sep, an, binh, chi = self.team()                    # chi ở ngoài nhóm
        s, b = self.number("sep"), self.number("binh")
        an.send(MSG, "doan", "hi")
        self.assertEqual(binh.recv()[0], CHAT)
        self.expect(f"[ROUTE]  CHAT: dùng socket #{s} (sep), #{b} (binh)\n")
        binh.close()
        self.assertEqual(an.recv(), (NOTICE, ["binh đã offline"]))
        self.expect(f"[CLOSE]  socket #{b} (binh)")
        an.send(MSG, "doan", "hi")
        self.expect(f"[ROUTE]  CHAT: dùng socket #{s} (sep); đang offline: binh\n")

    def test_login_elsewhere(self):
        old = self.peer("an")
        first = self.number("an")
        self.peers.append(Peer(self.server, "an"))
        self.assertEqual(old.recv()[1][0], "REPLACED")
        self.expect(f"[LOGIN]  socket #{first} không còn là của an")
        self.assertNotEqual(self.number("an"), first)

    def test_split_packet(self):
        an = self.peer("an")
        data = pack(LIST)
        an.sock.sendall(data[:2])
        self.expect("[UNPACK] còn 2 byte chưa đủ 1 gói, chờ nhận thêm")
        an.sock.sendall(data[2:])
        self.assertEqual(an.recv()[0], USERS)
        self.expect("[UNPACK] tách được 1 gói LIST, 0 trường")

    def test_heartbeat_is_hidden(self):
        an = self.peer("an")
        an.ask(LIST)
        self.expect(f"[SEND]   socket #{self.number('an')} (an): ")
        time.sleep(0.2)
        before = self.server.log()
        for _ in range(5):
            self.assertEqual(an.ask(PING), (PONG, []))
        time.sleep(0.2)
        self.assertEqual(self.server.log(), before)


class TestTraceOff(ServerCase):
    def test_no_trace_lines(self):
        _, an, binh, _ = self.team()
        an.send(MSG, "doan", "hi")
        self.assertEqual(binh.recv()[0], CHAT)
        self.assertNotIn("socket #", self.server.log())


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
        self.type(an, "/users")
        self.expect(an_out, "LỖI NOT_LOGGED_IN")
        self.type(an, "/register an2 1234")
        self.expect(an_out, "đã tạo tài khoản an2")
        self.type(sep, "/login sep mk_sep")
        self.expect(sep_out, "xin chào sep")
        self.type(an, "/login an mk_an")
        self.expect(sep_out, "* an đã online")
        self.type(sep, "/users")
        self.expect(sep_out, "Có 3 người, 2 đang online:")
        self.expect(sep_out, "○ an2")
        self.type(sep, "/pm an chỉ mình bạn thấy")
        self.expect(an_out, "[riêng] sep: chỉ mình bạn thấy")

        self.type(an, "chưa chọn nhóm mà gõ")
        self.expect(an_out, "chưa chọn nhóm")
        self.type(sep, "/create doan")
        self.expect(sep_out, "đã tạo nhóm doan, bạn là admin")
        self.type(sep, "/add an")
        self.expect(an_out, "* [doan] sep đã thêm an")
        self.type(an, "/chat doan")
        self.type(an, "chào nhóm")
        self.expect(sep_out, "[doan] an: chào nhóm")
        self.type(an, "/groups")
        self.expect(an_out, "doan: admin sep, thành viên sep, an")
        self.type(an, "/kick sep")
        self.expect(an_out, "LỖI NO_PERMISSION")
        self.type(sep, "/kick an")
        self.expect(an_out, "sep đã đưa an ra khỏi nhóm")
        self.type(an, "còn nói được không")
        self.expect(an_out, "LỖI NOT_MEMBER")
        self.type(sep, "/leave")
        self.expect(sep_out, "* [doan] sep đã rời nhóm")
        self.type(sep, "/create tam")
        self.expect(sep_out, "đã tạo nhóm tam")
        self.type(sep, "/delete")
        self.expect(sep_out, "* [tam] sep đã xóa nhóm")
        self.type(sep, "/pm an")
        self.expect(sep_out, "sai lệnh")
        self.type(sep, "/quit")
        self.assertEqual(sep.wait(5), 0)
        self.expect(an_out, "* sep đã offline")

    def test_reconnect_after_server_restart(self):
        sep, sep_out = self.client()
        an, an_out = self.client()
        self.type(sep, "/login sep mk_sep")
        self.expect(sep_out, "xin chào sep")
        self.type(an, "/login an mk_an")
        self.expect(an_out, "xin chào an")
        self.type(sep, "/create doan")
        self.type(sep, "/add an")
        self.expect(an_out, "sep đã thêm an")
        self.type(an, "/chat doan")

        self.server.stop()
        self.expect(an_out, "mất kết nối")
        self.type(an, "tin gửi lúc đứt")
        self.expect(an_out, "chưa gửi được")
        self.server.start()
        self.expect(sep_out, "xin chào sep", times=2)       # tự đăng nhập lại
        self.expect(an_out, "xin chào an", times=2)
        self.type(an, "tôi quay lại rồi")                   # vẫn ở trong nhóm cũ
        self.expect(sep_out, "[doan] an: tôi quay lại rồi")


if __name__ == "__main__":
    unittest.main()
