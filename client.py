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

from packet import (CHAT, DEAD_AFTER, ERROR, KICK, LIST, LOGIN, MAX_TEXT, MSG, NOTICE, OK,
                    PING, PING_EVERY, PM, PONG, PORT, PRIVATE, REGISTER, USERS, WELCOME,
                    PacketReader, pack)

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
        elif msg_type == ERROR and fields[0] in ("KICKED", "REPLACED", "BAD_LOGIN"):
            self.account = None         # không tự đăng nhập lại nữa
        self.on_packet(msg_type, fields)


# ---------- Giao diện dòng lệnh ----------

HELP = """Lệnh:
  /register <tên> <mật khẩu>   đăng ký
  /login <tên> <mật khẩu>      đăng nhập
  /pm <tên> <nội dung>         nhắn riêng
  /list                        ai đang online
  /kick <tên>                  đuổi khỏi phòng (chỉ admin)
  /help                        xem lại các lệnh
  /quit                        thoát
Gõ chữ bình thường rồi Enter để chat nhóm."""


def show(msg_type, fields):
    """In một gói tin nhận từ server."""
    if msg_type == CHAT:
        print(f"[{fields[0]}] {fields[1]}")
    elif msg_type == PRIVATE:
        print(f"[{fields[0]} -> riêng bạn] {fields[1]}")
    elif msg_type == USERS:
        print(f"Đang online ({len(fields)}): {', '.join(fields)}")
    elif msg_type == NOTICE:
        print(f"* {fields[0]}")
    elif msg_type == WELCOME:
        print(f"(xin chào {fields[0]}, vai trò: {fields[1]})")
    elif msg_type == OK:
        print(f"(OK: {fields[0]})")
    elif msg_type == ERROR:
        print(f"(LỖI {fields[0]}: {fields[1]})")


def run_command(conn, line):
    """Thực hiện một dòng người dùng gõ. Trả về False nếu gõ sai lệnh."""
    if not line.startswith("/"):
        sent = conn.send(MSG, line)
    else:
        command, *args = line.split(maxsplit=2)     # tối đa 3 phần: lệnh, tên, phần còn lại
        if command == "/register" and len(args) == 2:
            sent = conn.send(REGISTER, *args)
        elif command == "/login" and len(args) == 2:
            sent = conn.login(*args)
        elif command == "/pm" and len(args) == 2:
            sent = conn.send(PM, *args)
        elif command == "/kick" and len(args) == 1:
            sent = conn.send(KICK, *args)
        elif command == "/list" and not args:
            sent = conn.send(LIST)
        else:
            return False
    if not sent:
        print("(đang mất kết nối, chưa gửi được)")
    return True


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
        elif line and not run_command(conn, line):
            print("(sai lệnh, gõ /help để xem cách dùng)")
    # Chương trình kết thúc thì hệ điều hành tự đóng socket và gửi FIN cho server.


if __name__ == "__main__":
    main()
