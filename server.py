"""
server.py -- server chat nội bộ, 1 luồng, dùng select() (Beej mục 7.3).

Mọi tài khoản đều thấy nhau và nhắn riêng được cho nhau. Chat nhóm thì chỉ thành viên
của nhóm mới gửi và nhận được. Người tạo nhóm là admin của nhóm đó.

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
from groups import Groups
from packet import (ADD, CHAT, CREATE, DEAD_AFTER, DELETE, ERROR, GROUP, GROUPS, KICK, LEAVE,
                    LIST, LOGIN, MAX_NAME, MAX_TEXT, MSG, NOTICE, OK, PING, PM, PONG, PORT, PRIVATE,
                    REGISTER, USERS, WELCOME, PacketReader, pack)

MAX_CLIENTS = 500               # select() trên Windows chỉ theo dõi được 512 socket
MAX_OUTBUF = 1024 * 1024        # client để dồn quá 1 MB chưa nhận thì bị ngắt
MAX_ACCOUNTS = 1000             # để danh sách tài khoản luôn vừa trong một gói (64 KB)


class Client:
    """Trạng thái của một kết nối."""

    def __init__(self, addr, number):
        self.addr = addr
        self.number = number                # số hiệu socket do hệ điều hành cấp, dùng cho --trace
        self.name = ""                      # rỗng = CHƯA đăng nhập
        self.reader = PacketReader()        # byte nhận được, chờ ghép thành gói
        self.outbuf = bytearray()           # byte chờ gửi đi
        self.last_seen = time.monotonic()   # lần cuối nghe thấy client này
        self.closing = False                # True = gửi nốt outbuf rồi đóng

    def __str__(self):
        return self.name or f"{self.addr[0]}:{self.addr[1]}"


clients = {}        # socket -> Client, mọi kết nối
online = {}         # tên -> Client, chỉ những người đã đăng nhập
accounts = None     # Accounts, tạo trong main()
groups = None       # Groups, tạo trong main()
tracing = False     # True khi chạy với --trace


def log(text):
    now = time.time()
    print(f"{time.strftime('%H:%M:%S', time.localtime(now))}.{int(now * 1000) % 1000:03d} {text}")


# ---------- Trace: cho thấy socket đang làm gì ----------
# Chỉ in số byte và loại tin, KHÔNG in nội dung hay mật khẩu.
# Bỏ qua PING/PONG, nếu không cứ 2 giây mỗi client lại in thêm mấy dòng.

TYPE_NAMES = {REGISTER: "REGISTER", LOGIN: "LOGIN", MSG: "MSG", PM: "PM", LIST: "LIST",
              KICK: "KICK", PING: "PING", GROUPS: "GROUPS", CREATE: "CREATE", ADD: "ADD",
              LEAVE: "LEAVE", DELETE: "DELETE", CHAT: "CHAT", PRIVATE: "PRIVATE",
              NOTICE: "NOTICE"}
HEARTBEAT = (pack(PING), pack(PONG))


def trace(step, text):
    if tracing:
        log(f"[{step}]".ljust(9) + text)


def trace_route(msg_type, names, exclude=None):
    """In bước tra bảng online: tên người nhận -> socket sẽ dùng để gửi."""
    if not tracing:
        return
    names = [name for name in names if name != exclude]
    found = [f"#{online[name].number} ({name})" for name in names if name in online]
    offline = [name for name in names if name not in online]
    text = "dùng socket " + ", ".join(found) if found else "không có socket nào để gửi"
    if offline:
        text += f"; đang offline: {', '.join(offline)}"
    trace("ROUTE", f"{TYPE_NAMES[msg_type]}: {text}")


# ---------- Gửi ----------
# Không gửi thẳng ra socket mà xếp vào outbuf, vòng lặp chính sẽ gửi khi socket sẵn sàng.
# Nhờ vậy một client mạng chậm hoặc bị treo không làm cả server phải đứng chờ.

def queue(client, data):
    client.outbuf += data


def send(client, msg_type, *fields):
    queue(client, pack(msg_type, *fields))


def send_many(names, exclude, msg_type, *fields):
    """Gửi cho những người trong names đang online, trừ người tên exclude."""
    trace_route(msg_type, names, exclude)
    data = pack(msg_type, *fields)          # đóng gói một lần, dùng cho mọi người
    for name in names:
        if name != exclude and name in online:
            queue(online[name], data)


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
        left = len(client.outbuf) - sent
        trace("SEND", f"socket #{client.number} ({client}): {sent} byte"
                      + (f", còn {left} byte chờ gửi" if left else ""))
    del client.outbuf[:sent]
    if client.closing and not client.outbuf:
        drop_client(sock, "server chủ động đóng")


# ---------- Tiện ích ----------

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

# Tài khoản

def do_register(client, name, password):
    if not valid_name(name):
        send(client, ERROR, "BAD_NAME", f"tên chỉ gồm chữ, số, dấu _ và tối đa {MAX_NAME} byte")
    elif not 4 <= len(password) <= 64:
        send(client, ERROR, "BAD_PASSWORD", "mật khẩu phải dài 4-64 ký tự")
    elif len(accounts.users) >= MAX_ACCOUNTS:
        send(client, ERROR, "SERVER_FULL", "server đã đủ số tài khoản")
    elif not accounts.register(name, password):
        send(client, ERROR, "NAME_TAKEN", f"tên {name} đã có người dùng")
    else:
        log(f"{client} đăng ký tài khoản {name}")
        send(client, OK, f"đã tạo tài khoản {name}, hãy đăng nhập")


def do_login(client, name, password):
    if client.name:
        send(client, ERROR, "ALREADY_LOGGED_IN", f"bạn đang đăng nhập là {client.name}")
        return
    if not accounts.check(name, password):
        # Không nói rõ sai tên hay sai mật khẩu, để người lạ không dò được tên nào tồn tại.
        log(f"{client} đăng nhập sai")
        send(client, ERROR, "BAD_LOGIN", "sai tên hoặc mật khẩu")
        return

    # Phiên cũ còn đó thường là do mạng đứt mà server chưa kịp biết.
    # Người mới có đúng mật khẩu nên được thay thế phiên cũ, nhờ vậy kết nối lại được ngay.
    old = online.get(name)
    log(f"{client} đăng nhập là {name}")
    client.name = name                          # từ đây, kết nối này LÀ của name
    online[name] = client
    trace("LOGIN", f"socket #{client.number} là của {name}")
    send(client, WELCOME, name)
    if old is None:
        send_many(online, name, NOTICE, f"{name} đã online")
    else:
        log(f"đóng phiên cũ của {name} ở {old.addr[0]}:{old.addr[1]}")
        trace("LOGIN", f"socket #{old.number} không còn là của {name}")
        old.name = ""                           # để lúc đóng không báo nhầm "đã offline"
        send(old, ERROR, "REPLACED", "tài khoản vừa đăng nhập ở nơi khác")
        old.closing = True


def do_list(client):
    fields = []
    for name in sorted(accounts.users):
        fields += [name, "online" if name in online else "offline"]
    send(client, USERS, *fields)


def do_ping(client):
    send(client, PONG)


# Nhắn tin. Người gửi do server điền, client không tự khai được nên không mạo danh được.

def do_pm(client, to, text):
    if not valid_text(text):
        send(client, ERROR, *BAD_TEXT)
    elif to not in accounts.users:
        send(client, ERROR, "NO_USER", f"không có tài khoản {to}")
    elif to not in online:
        trace_route(PRIVATE, [to])
        send(client, ERROR, "USER_OFFLINE", f"{to} không online, tin chưa được gửi")
    else:
        log(f"{client} -> {to}: {len(text.encode('utf-8'))} byte")
        trace_route(PRIVATE, [to])
        send(online[to], PRIVATE, client.name, text)
        send(client, OK, f"đã chuyển tin cho {to}")


def do_msg(client, group, text):
    if not is_member(client, group):
        return
    if not valid_text(text):
        send(client, ERROR, *BAD_TEXT)
        return
    log(f"{client} -> nhóm {group}: {len(text.encode('utf-8'))} byte")
    send_many(groups.members(group), client.name, CHAT, group, client.name, text)


# Nhóm

def is_member(client, group):
    """Kiểm tra client có trong nhóm không, nếu không thì báo lỗi luôn."""
    if client.name in groups.members(group):
        return True
    send(client, ERROR, "NOT_MEMBER", f"bạn không ở trong nhóm {group}")
    return False


def is_admin(client, group):
    """Kiểm tra client có phải admin của nhóm không, nếu không thì báo lỗi luôn."""
    if not is_member(client, group):
        return False
    if client.name == groups.admin(group):
        return True
    send(client, ERROR, "NO_PERMISSION",
         f"chỉ admin nhóm {group} ({groups.admin(group)}) mới làm được việc này")
    return False


def do_groups(client):
    mine = groups.of(client.name)
    for group in mine:
        send(client, GROUP, group, groups.admin(group), ", ".join(groups.members(group)))
    send(client, OK, f"bạn đang ở {len(mine)} nhóm")


def do_create(client, group):
    if not valid_name(group):
        send(client, ERROR, "BAD_NAME", f"tên chỉ gồm chữ, số, dấu _ và tối đa {MAX_NAME} byte")
    elif not groups.create(group, client.name):
        send(client, ERROR, "NAME_TAKEN", f"đã có nhóm tên {group}")
    else:
        log(f"{client} tạo nhóm {group}")
        send(client, OK, f"đã tạo nhóm {group}, bạn là admin")


def do_add(client, group, name):
    if not is_admin(client, group):
        return
    if name not in accounts.users:
        send(client, ERROR, "NO_USER", f"không có tài khoản {name}")
    elif name in groups.members(group):
        send(client, ERROR, "ALREADY_MEMBER", f"{name} đã ở trong nhóm {group}")
    else:
        log(f"{client} thêm {name} vào nhóm {group}")
        groups.add(group, name)
        send_many(groups.members(group), None, NOTICE, f"[{group}] {client.name} đã thêm {name}")


def do_kick(client, group, name):
    if not is_admin(client, group):
        return
    if name == client.name:
        send(client, ERROR, "BAD_REQUEST", "không thể tự đuổi mình, hãy dùng lệnh rời nhóm")
    elif name not in groups.members(group):
        send(client, ERROR, "NO_USER", f"{name} không ở trong nhóm {group}")
    else:
        log(f"{client} đuổi {name} khỏi nhóm {group}")
        # Báo trước khi xóa, để cả người bị đuổi cũng nhận được thông báo.
        send_many(groups.members(group), None, NOTICE,
                  f"[{group}] {client.name} đã đưa {name} ra khỏi nhóm")
        groups.remove(group, name)


def do_leave(client, group):
    if not is_member(client, group):
        return
    log(f"{client} rời nhóm {group}")
    was_admin = groups.admin(group) == client.name
    send_many(groups.members(group), None, NOTICE, f"[{group}] {client.name} đã rời nhóm")
    groups.remove(group, client.name)
    if was_admin and groups.members(group):
        send_many(groups.members(group), None, NOTICE,
                  f"[{group}] {groups.admin(group)} là admin mới")


def do_delete(client, group):
    if not is_admin(client, group):
        return
    log(f"{client} xóa nhóm {group}")
    # Báo trước khi xóa, vì xóa rồi thì không còn biết ai từng ở trong nhóm.
    send_many(groups.members(group), None, NOTICE, f"[{group}] {client.name} đã xóa nhóm")
    groups.delete(group)


# ---------- Phân quyền ----------
# Có 4 mức: khách -> đã đăng nhập -> thành viên nhóm -> admin nhóm.
# Bảng này chặn mức đầu tiên. Hai mức sau tùy từng nhóm nên is_member() và is_admin() lo.

# loại tin -> (hàm xử lý, số trường, có cần đăng nhập không)
COMMANDS = {
    REGISTER: (do_register, 2, False),
    LOGIN:    (do_login,    2, False),
    PING:     (do_ping,     0, False),
    LIST:     (do_list,     0, True),
    PM:       (do_pm,       2, True),
    MSG:      (do_msg,      2, True),
    GROUPS:   (do_groups,   0, True),
    CREATE:   (do_create,   1, True),
    ADD:      (do_add,      2, True),
    KICK:     (do_kick,     2, True),
    LEAVE:    (do_leave,    1, True),
    DELETE:   (do_delete,   1, True),
}


def handle_packet(client, msg_type, fields):
    if msg_type not in COMMANDS:
        send(client, ERROR, "BAD_REQUEST", f"không có loại tin {msg_type}")
        return
    handler, field_count, need_login = COMMANDS[msg_type]
    if need_login and not client.name:
        send(client, ERROR, "NOT_LOGGED_IN", "bạn phải đăng nhập trước")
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
        del online[client.name]
        send_many(online, None, NOTICE, f"{client.name} đã offline")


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
        return                                  # phiên cũ đã bị thay thế, bỏ qua lệnh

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
        return
    if tracing and client.reader.buffer:
        trace("UNPACK", f"còn {len(client.reader.buffer)} byte chưa đủ 1 gói, chờ nhận thêm")


def drop_dead_clients():
    """Ngắt client im lặng quá lâu (rút mạng, máy treo: TCP không báo gì) hoặc nhận quá chậm."""
    now = time.monotonic()
    for sock, client in list(clients.items()):
        if now - client.last_seen > DEAD_AFTER:
            drop_client(sock, f"im lặng quá {DEAD_AFTER} giây")
        elif len(client.outbuf) > MAX_OUTBUF:
            drop_client(sock, "nhận quá chậm")


def main():
    global accounts, groups, tracing
    here = os.path.dirname(os.path.abspath(__file__))
    parser = argparse.ArgumentParser(description="Server chat")
    parser.add_argument("--host", default="", help="mặc định: nghe trên mọi card mạng")
    parser.add_argument("--port", type=int, default=PORT)
    parser.add_argument("--trace", action="store_true", help="in từng bước của socket")
    parser.add_argument("--data", default=here, help="thư mục chứa users.json và groups.json")
    args = parser.parse_args()
    tracing = args.trace

    # Để log tiếng Việt và hiện ngay, kể cả khi ghi ra file.
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    accounts = Accounts(os.path.join(args.data, "users.json"))
    groups = Groups(os.path.join(args.data, "groups.json"))
    listener = make_listener(args.host, args.port)
    trace("LISTEN", f"socket #{listener.fileno()} chỉ để chờ kết nối mới")
    log(f"đang nghe ở cổng {args.port}, có {len(accounts.users)} tài khoản, "
        f"{len(groups.groups)} nhóm")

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
