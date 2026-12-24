"""
client.py -- client chat dòng lệnh.

Chạy:  python client.py <host>          ví dụ: python client.py 127.0.0.1

Client phải làm 2 việc cùng lúc nên dùng 2 luồng (thread):
    - luồng chính: đọc bàn phím rồi gửi
    - luồng mạng:  kết nối, nhận tin, gửi PING, tự kết nối lại khi đứt (lớp Connection)
"""
import argparse
import select
import socket
import sys
import threading
import time

from packet import (ADD, CHAT, CREATE, DEAD_AFTER, DELETE, ERROR, GROUP, GROUPS, KICK, LEAVE, LIST,
                    LOGIN, MAX_TEXT, MSG, NOTICE, OK, PING, PING_EVERY, PM, PONG, PORT, PRIVATE,
                    REGISTER, USERS, WELCOME, PacketReader, pack)

MAX_RETRY_DELAY = 4     # giây, khoảng chờ lâu nhất giữa hai lần thử kết nối lại


class Connection:
    """Giữ liên lạc với server: phát hiện đứt, kết nối lại, đăng nhập lại.

    on_packet(loại, [các trường]) được gọi khi nhận một gói.
    on_status(chuỗi) được gọi khi kết nối thay đổi trạng thái.
    """

    def __init__(self, host, port, on_packet, on_status):
        self.host, self.port = host, port
        self.on_packet, self.on_status = on_packet, on_status
        self.sock = None                # None = đang không có kết nối
        self.lock = threading.Lock()    # hai luồng cùng gửi: không cho gói này xen giữa gói kia
        self.trying = None              # (tên, mật khẩu) vừa gửi đi, chờ server trả lời
        self.account = None             # (tên, mật khẩu) đã đúng, dùng để tự đăng nhập lại

    def send(self, msg_type, *fields):
        """Trả về False nếu đang mất kết nối. True KHÔNG có nghĩa là bên kia đã nhận."""
        data = pack(msg_type, *fields)
        with self.lock:
            if self.sock is None:
                return False
            try:
                self.sock.sendall(data)
                return True
            except OSError:
                # Có thể mới gửi được nửa gói: bỏ kết nối này, luồng mạng sẽ kết nối lại.
                try:
                    self.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                self.sock = None
                return False

    def login(self, name, password):
        self.trying = (name, password)
        return self.send(LOGIN, name, password)

    def run(self):
        """Vòng lặp của luồng mạng: kết nối -> nhận tin tới khi đứt -> kết nối lại."""
        delay = 0.5
        while True:
            try:
                sock = socket.create_connection((self.host, self.port), timeout=5)
            except OSError as e:
                self.on_status(f"chưa kết nối được ({e}), thử lại sau {delay} giây")
            else:
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                with self.lock:
                    self.sock = sock
                self.on_status("đã kết nối")
                if self.account:
                    self.login(*self.account)

                started = time.monotonic()
                reason = self.receive_until_lost(sock)
                with self.lock:
                    self.sock = None
                sock.close()
                self.on_status(f"mất kết nối: {reason}")
                if time.monotonic() - started > MAX_RETRY_DELAY:
                    delay = 0.5         # kết nối vừa rồi dùng được, bắt đầu đếm lại từ đầu
            # Chờ lâu dần, để server vừa sống lại không bị mọi client dồn vào cùng lúc.
            time.sleep(delay)
            delay = min(delay * 2, MAX_RETRY_DELAY)

    def receive_until_lost(self, sock):
        """Nhận và xử lý gói tin. Trả về lý do khi mất kết nối."""
        reader = PacketReader()
        last_heard = time.monotonic()
        last_ping = 0
        while True:
            now = time.monotonic()
            if now - last_heard > DEAD_AFTER:
                return f"server im lặng quá {DEAD_AFTER} giây"
            if now - last_ping >= PING_EVERY:
                self.send(PING)
                last_ping = now

            readable, _, _ = select.select([sock], [], [], 0.5)
            if not readable:
                continue
            try:
                data = sock.recv(65536)
            except OSError as e:
                return str(e)
            if data == b"":
                return "server đóng kết nối"
            last_heard = time.monotonic()
            reader.feed(data)
            try:
                while (packet := reader.next_packet()) is not None:
                    self.handle_packet(*packet)
            except (ValueError, IndexError) as e:
                return f"server gửi gói sai định dạng: {e}"

    def handle_packet(self, msg_type, fields):
        if msg_type == PONG:
            return                      # chỉ để biết server còn sống
        if msg_type == WELCOME:
            self.account = self.trying
        elif msg_type == ERROR and fields[0] in ("REPLACED", "BAD_LOGIN"):
            self.account = None         # không tự đăng nhập lại nữa
        self.on_packet(msg_type, fields)


# ---------- Giao diện dòng lệnh ----------

HELP = """Tài khoản:
  /register <tên> <mật khẩu>   đăng ký
  /login <tên> <mật khẩu>      đăng nhập
  /users                       mọi người, ai đang online
  /pm <tên> <nội dung>         nhắn riêng
Nhóm:
  /create <nhóm>               tạo nhóm, bạn là admin
  /groups                      các nhóm của bạn
  /chat <nhóm>                 chọn nhóm để chat, sau đó cứ gõ chữ rồi Enter
  /add <tên>                   thêm người vào nhóm đang chọn (admin nhóm)
  /kick <tên>                  đuổi người khỏi nhóm đang chọn (admin nhóm)
  /leave                       rời nhóm đang chọn
  /delete                      xóa nhóm đang chọn (admin nhóm)
Khác:
  /help  /quit"""


def show(msg_type, fields):
    """In một gói tin nhận từ server."""
    if msg_type == CHAT:
        print(f"[{fields[0]}] {fields[1]}: {fields[2]}")
    elif msg_type == PRIVATE:
        print(f"[riêng] {fields[0]}: {fields[1]}")
    elif msg_type == USERS:
        names, states = fields[0::2], fields[1::2]      # tên và trạng thái nằm xen kẽ
        print(f"Có {len(names)} người, {states.count('online')} đang online:")
        for name, state in zip(names, states):
            print(f"  {'●' if state == 'online' else '○'} {name}")
    elif msg_type == GROUP:
        print(f"  {fields[0]}: admin {fields[1]}, thành viên {fields[2]}")
    elif msg_type == NOTICE:
        print(f"* {fields[0]}")
    elif msg_type == WELCOME:
        print(f"(xin chào {fields[0]}! /users xem mọi người, /groups xem nhóm của bạn)")
    elif msg_type == OK:
        print(f"(OK: {fields[0]})")
    elif msg_type == ERROR:
        print(f"(LỖI {fields[0]}: {fields[1]})")


class CommandLine:
    """Đổi những gì người dùng gõ thành gói tin."""

    # lệnh -> (loại tin, số tham số, có kèm tên nhóm đang chọn không)
    COMMANDS = {
        "/register": (REGISTER, 2, False),
        "/users":    (LIST,     0, False),
        "/pm":       (PM,       2, False),
        "/groups":   (GROUPS,   0, False),
        "/create":   (CREATE,   1, False),
        "/add":      (ADD,      1, True),
        "/kick":     (KICK,     1, True),
        "/leave":    (LEAVE,    0, True),
        "/delete":   (DELETE,   0, True),
    }

    def __init__(self, conn):
        self.conn = conn
        self.group = None           # nhóm đang chọn

    def handle(self, line):
        """Thực hiện một dòng. Trả về câu cần báo cho người dùng, None nếu không có gì."""
        if not line.startswith("/"):
            if self.group is None:
                return "chưa chọn nhóm: /chat <nhóm> để chọn, /create <nhóm> để tạo mới"
            return self.report(self.conn.send(MSG, self.group, line))

        command, *args = line.split(maxsplit=2)     # tối đa 3 phần: lệnh, tên, phần còn lại
        if command == "/login" and len(args) == 2:
            return self.report(self.conn.login(*args))
        if command == "/chat" and len(args) == 1:
            self.group = args[0]
            return f"đang chat trong nhóm {self.group}"

        msg_type, arg_count, with_group = self.COMMANDS.get(command, (None, None, None))
        if msg_type is None or len(args) != arg_count:
            return "sai lệnh, gõ /help để xem cách dùng"
        if with_group:
            if self.group is None:
                return "chưa chọn nhóm: /chat <nhóm> để chọn"
            args = [self.group, *args]
        sent = self.conn.send(msg_type, *args)
        if sent and command == "/create":
            self.group = args[0]                    # tạo xong thì chat luôn trong nhóm đó
        elif sent and command == "/leave":
            self.group = None
        return self.report(sent)

    @staticmethod
    def report(sent):
        return None if sent else "đang mất kết nối, chưa gửi được"


def main():
    parser = argparse.ArgumentParser(description="Client chat")
    parser.add_argument("host", help="địa chỉ server, ví dụ 127.0.0.1")
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    print(HELP)
    conn = Connection(args.host, args.port, show, lambda text: print(f"({text})"))
    # daemon=True: luồng chính kết thúc thì luồng này tự dừng theo
    threading.Thread(target=conn.run, daemon=True).start()
    commands = CommandLine(conn)

    while True:
        try:
            line = input().strip()
        except (EOFError, KeyboardInterrupt):       # Ctrl-D, Ctrl-Z hoặc Ctrl-C
            break
        if line == "/quit":
            break
        if line == "/help":
            print(HELP)
        elif len(line.encode("utf-8")) > MAX_TEXT:
            print(f"(dài quá {MAX_TEXT} byte, không gửi)")
        elif line and (answer := commands.handle(line)):
            print(f"({answer})")
    # Chương trình kết thúc thì hệ điều hành tự đóng socket và gửi FIN cho server.


if __name__ == "__main__":
    main()
