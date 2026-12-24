"""
server.py -- server chat nhiều người, 1 luồng, dùng select() (Beej mục 7.3).

Chạy:  python server.py                 (dừng: Ctrl-C)
       python server.py --port 5000     đổi cổng
       python server.py --trace         in từng bước của socket (để demo, tắt khi đo tốc độ)
"""
import argparse
import os
import select
import socket
import sys
import time

from accounts import Accounts
from packet import (CHAT, DEAD_AFTER, ERROR, KICK, LIST, LOGIN, MAX_NAME, MAX_TEXT, MSG,
                    NOTICE, OK, PING, PM, PONG, PORT, PRIVATE, REGISTER, USERS, WELCOME,
                    PacketReader, pack)

MAX_CLIENTS = 500               # select() trên Windows chỉ theo dõi được 512 socket
MAX_OUTBUF = 1024 * 1024        # client để dồn quá 1 MB chưa nhận thì bị ngắt


class Client:
    """Trạng thái của một kết nối."""

    def __init__(self, addr, number):
        self.addr = addr
        self.number = number                # số hiệu socket do hệ điều hành cấp, dùng cho --trace
        self.name = ""                      # rỗng = CHƯA đăng nhập
        self.role = ""                      # "user" hoặc "admin"
        self.reader = PacketReader()        # byte nhận được, chờ ghép thành gói
        self.outbuf = bytearray()           # byte chờ gửi đi
        self.last_seen = time.monotonic()   # lần cuối nghe thấy client này
        self.closing = False                # True = gửi nốt outbuf rồi đóng

    def __str__(self):
        return self.name or f"{self.addr[0]}:{self.addr[1]}"


clients = {}        # socket -> Client. Đây là bảng "socket nào là của ai".
accounts = None     # Accounts, tạo trong main()
tracing = False     # True khi chạy với --trace


def log(text):
    now = time.time()
    print(f"{time.strftime('%H:%M:%S', time.localtime(now))}.{int(now * 1000) % 1000:03d} {text}")


# ---------- Trace: cho thấy socket đang làm gì ----------
# Chỉ in số byte và loại tin, KHÔNG in nội dung hay mật khẩu.
# Bỏ qua PING/PONG, nếu không cứ 2 giây mỗi client lại in thêm mấy dòng.

TYPE_NAMES = {REGISTER: "REGISTER", LOGIN: "LOGIN", MSG: "MSG", PM: "PM", LIST: "LIST",
              KICK: "KICK", PING: "PING"}
HEARTBEAT = (pack(PING), pack(PONG))


def trace(step, text):
    if tracing:
        log(f"[{step}]".ljust(9) + text)


# ---------- Gửi ----------
# Không gửi thẳng ra socket mà xếp vào outbuf, vòng lặp chính sẽ gửi khi socket sẵn sàng.
# Nhờ vậy một client mạng chậm hoặc bị treo không làm cả server phải đứng chờ.

def queue(client, data):
    client.outbuf += data


def send(client, msg_type, *fields):
    queue(client, pack(msg_type, *fields))


def broadcast(msg_type, *fields, exclude=None):
    """Gửi cho mọi người ĐÃ ĐĂNG NHẬP, trừ exclude."""
    data = pack(msg_type, *fields)          # đóng gói một lần, dùng cho mọi người
    for client in clients.values():
        if client.name and client is not exclude:
            queue(client, data)


def flush(sock):
    """Gửi bớt outbuf. send() có thể chỉ nhận một phần, phần còn lại để lần sau."""
    client = clients[sock]
    try:
        sent = sock.send(client.outbuf)
    except BlockingIOError:
        return
    except OSError as e:
        drop_client(sock, f"lỗi gửi: {e}")
        return
    if tracing and client.outbuf not in HEARTBEAT:
        trace("SEND", f"socket #{client.number} ({client}): {sent} byte")
    del client.outbuf[:sent]
    if client.closing and not client.outbuf:
        drop_client(sock, "server chủ động đóng")


# ---------- Tiện ích ----------

def find_online(name):
    """Tra bảng: tên -> Client. Trả về None nếu người đó không online."""
    for client in clients.values():
        if client.name == name:
            return client
    return None


def close_session(client, code, text):
    """Đuổi một người đang online: báo lý do, gửi xong thì đóng kết nối."""
    client.name = ""                        # từ giờ không còn tính là online
    send(client, ERROR, code, text)
    client.closing = True


def valid_name(name):
    return (name.replace("_", "").isalnum()             # chữ, số, dấu _; không có dấu cách
            and len(name.encode("utf-8")) <= MAX_NAME)


def valid_text(text):
    # Cấm ký tự điều khiển: xuống dòng có thể dùng để giả một dòng chat của người khác.
    return (text.strip() != ""
            and len(text.encode("utf-8")) <= MAX_TEXT
            and not any((ord(c) < 32 and c != "\t") or ord(c) == 127 for c in text))


BAD_TEXT = ("BAD_TEXT", f"tin rỗng, dài quá {MAX_TEXT} byte hoặc có ký tự cấm")


# ---------- Các chức năng ----------

def do_register(client, name, password):
    if not valid_name(name):
        send(client, ERROR, "BAD_NAME", f"tên chỉ gồm chữ, số, dấu _ và tối đa {MAX_NAME} byte")
    elif not 4 <= len(password) <= 64:
        send(client, ERROR, "BAD_PASSWORD", "mật khẩu phải dài 4-64 ký tự")
    elif not accounts.register(name, password):
        send(client, ERROR, "NAME_TAKEN", f"tên {name} đã có người dùng")
    else:
        log(f"{client} đăng ký tài khoản {name}")
        send(client, OK, f"đã tạo tài khoản {name}, hãy đăng nhập")


def do_login(client, name, password):
    if client.name:
        send(client, ERROR, "ALREADY_LOGGED_IN", f"bạn đang đăng nhập là {client.name}")
        return
    role = accounts.check(name, password)
    if role is None:
        # Không nói rõ sai tên hay sai mật khẩu, để người lạ không dò được tên nào tồn tại.
        log(f"{client} đăng nhập sai")
        send(client, ERROR, "BAD_LOGIN", "sai tên hoặc mật khẩu")
        return

    # Phiên cũ còn đó thường là do mạng đứt mà server chưa kịp biết.
    # Người mới có đúng mật khẩu nên được thay thế phiên cũ, nhờ vậy kết nối lại được ngay.
    old = find_online(name)
    if old is not None:
        log(f"{name} đăng nhập ở nơi khác, đóng phiên cũ {old.addr[0]}:{old.addr[1]}")
        close_session(old, "REPLACED", "tài khoản vừa đăng nhập ở nơi khác")

    log(f"{client} đăng nhập là {name} ({role})")
    client.name, client.role = name, role       # từ đây, socket này LÀ của name
    trace("LOGIN", f"socket #{client.number} là của {name}")
    send(client, WELCOME, name, role)
    if old is None:
        broadcast(NOTICE, f"{name} đã vào phòng", exclude=client)


def do_msg(client, text):
    if not valid_text(text):
        send(client, ERROR, *BAD_TEXT)
        return
    log(f"{client} -> nhóm: {len(text.encode('utf-8'))} byte")
    if tracing:
        targets = [f"#{c.number} ({c})" for c in clients.values() if c.name and c is not client]
        trace("ROUTE", f"{client} -> nhóm: dùng socket {', '.join(targets) or '(không có ai)'}")
    # Người gửi do server điền, client không tự khai được nên không mạo danh được.
    broadcast(CHAT, client.name, text, exclude=client)


def do_pm(client, to, text):
    target = find_online(to)
    if not valid_text(text):
        send(client, ERROR, *BAD_TEXT)
    elif target is None:
        send(client, ERROR, "USER_OFFLINE", f"{to} không online, tin chưa được gửi")
    else:
        log(f"{client} -> {to}: {len(text.encode('utf-8'))} byte")
        trace("ROUTE", f"{client} -> {to}: dùng socket #{target.number}")
        send(target, PRIVATE, client.name, text)
        send(client, OK, f"đã chuyển tin cho {to}")


def do_list(client):
    send(client, USERS, *sorted(c.name for c in clients.values() if c.name))


def do_kick(client, name):
    target = find_online(name)
    if target is None:
        send(client, ERROR, "USER_OFFLINE", f"{name} không online")
    elif target is client:
        send(client, ERROR, "BAD_REQUEST", "không thể tự đuổi mình")
    else:
        log(f"{client} đuổi {name}")
        close_session(target, "KICKED", f"bạn bị {client.name} đưa ra khỏi phòng")
        broadcast(NOTICE, f"{name} bị {client.name} đưa ra khỏi phòng")


def do_ping(client):
    send(client, PONG)


# ---------- Phân quyền ----------
# loại tin -> (hàm xử lý, số trường, quyền tối thiểu)

GUEST, USER, ADMIN = 0, 1, 2                    # khách chưa đăng nhập < user < admin
LEVEL = {"": GUEST, "user": USER, "admin": ADMIN}

COMMANDS = {
    REGISTER: (do_register, 2, GUEST),
    LOGIN:    (do_login,    2, GUEST),
    PING:     (do_ping,     0, GUEST),
    MSG:      (do_msg,      1, USER),
    PM:       (do_pm,       2, USER),
    LIST:     (do_list,     0, USER),
    KICK:     (do_kick,     1, ADMIN),
}


def handle_packet(client, msg_type, fields):
    if msg_type not in COMMANDS:
        send(client, ERROR, "BAD_REQUEST", f"không có loại tin {msg_type}")
        return
    handler, field_count, need = COMMANDS[msg_type]
    level = LEVEL[client.role]
    if level < need and level == GUEST:
        send(client, ERROR, "NOT_LOGGED_IN", "bạn phải đăng nhập trước")
    elif level < need:
        send(client, ERROR, "NO_PERMISSION", "chỉ admin mới dùng được lệnh này")
    elif len(fields) != field_count:
        send(client, ERROR, "BAD_REQUEST", "sai số trường")
    else:
        handler(client, *fields)


# ---------- Quản lý kết nối ----------

def make_listener(host, port):
    """socket -> bind -> listen"""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)        # IPv4, TCP
    if os.name == "posix":
        # Linux: chạy lại server ngay không bị "Address already in use".
        # Windows không cần, và ở đó tùy chọn này cho 2 server chiếm chung 1 cổng.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((host, port))
    listener.listen(128)
    listener.setblocking(False)
    return listener


def handle_new_connection(listener):
    try:
        sock, addr = listener.accept()          # socket MỚI, dành riêng cho client này
    except OSError as e:
        log(f"accept lỗi: {e}")
        return
    if len(clients) >= MAX_CLIENTS:
        log(f"đã đủ {MAX_CLIENTS} kết nối, từ chối {addr[0]}:{addr[1]}")
        sock.close()
        return
    sock.setblocking(False)
    # Tắt thuật toán Nagle: gửi tin nhỏ đi ngay, không đợi gom thêm hay đợi ACK.
    sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    clients[sock] = client = Client(addr, sock.fileno())
    log(f"kết nối mới từ {addr[0]}:{addr[1]}, tổng {len(clients)} kết nối")
    trace("ACCEPT", f"tạo socket #{client.number} dành riêng cho {client}")


def drop_client(sock, reason):
    """Đóng một kết nối và báo cho những người còn lại."""
    client = clients.pop(sock)
    sock.close()
    trace("CLOSE", f"socket #{client.number} ({client})")
    log(f"{client} ngắt kết nối: {reason}, còn {len(clients)} kết nối")
    if client.name:
        broadcast(NOTICE, f"{client.name} đã rời phòng")


def handle_client_data(sock):
    client = clients[sock]
    try:
        data = sock.recv(65536)
    except BlockingIOError:
        return
    except OSError as e:                        # ví dụ ConnectionResetError: nhận được RST
        drop_client(sock, f"lỗi nhận: {e}")
        return
    if data == b"":                             # nhận được FIN
        drop_client(sock, "client đóng kết nối")
        return
    if client.closing:
        return                                  # đang bị đuổi, không xử lý lệnh nữa

    client.last_seen = time.monotonic()
    if tracing and data not in HEARTBEAT:
        trace("RECV", f"socket #{client.number} ({client}): {len(data)} byte")
    client.reader.feed(data)
    try:
        # Một lần recv() có thể chứa 0, 1 hoặc nhiều gói hoàn chỉnh.
        while (packet := client.reader.next_packet()) is not None:
            if tracing and packet[0] != PING:
                trace("UNPACK", f"tách được 1 gói {TYPE_NAMES.get(packet[0], packet[0])}, "
                                f"{len(packet[1])} trường")
            handle_packet(client, *packet)
    except ValueError as e:
        drop_client(sock, f"gói tin sai định dạng: {e}")


def drop_dead_clients():
    """Ngắt client im lặng quá lâu (rút mạng, máy treo: TCP không báo gì) hoặc nhận quá chậm."""
    now = time.monotonic()
    for sock, client in list(clients.items()):
        if now - client.last_seen > DEAD_AFTER:
            drop_client(sock, f"im lặng quá {DEAD_AFTER} giây")
        elif len(client.outbuf) > MAX_OUTBUF:
            drop_client(sock, "nhận quá chậm")


def main():
    global accounts, tracing
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Server chat")
    parser.add_argument("--host", default="", help="mặc định: nghe trên mọi card mạng")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--accounts", default=os.path.join(here, "users.json"))
    parser.add_argument("--trace", action="store_true", help="in từng bước của socket")
    args = parser.parse_args()
    tracing = args.trace

    # Để log tiếng Việt và hiện ngay, kể cả khi ghi ra file.
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    accounts = Accounts(args.accounts)
    listener = make_listener(args.host, args.port)
    log(f"đang nghe ở cổng {args.port}, có {len(accounts.users)} tài khoản")
    trace("LISTEN", f"socket #{listener.fileno()} chỉ để chờ kết nối mới")

    while True:
        # Ngủ tới khi có socket đọc được, hoặc socket đang có dữ liệu chờ gửi mà gửi được.
        # Tối đa 0,5 giây thì dậy một lần để tìm client đã chết.
        waiting = [sock for sock, client in clients.items() if client.outbuf]
        readable, writable, _ = select.select([listener, *clients], waiting, [], 0.5)
        for sock in readable:
            if sock is listener:
                handle_new_connection(listener)
            else:
                handle_client_data(sock)
        for sock in writable:
            if sock in clients:                 # có thể vừa bị ngắt ở vòng lặp trên
                flush(sock)
        drop_dead_clients()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("server: dừng")
