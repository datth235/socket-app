"""
web_client.py -- client chat có giao diện web.

Chạy:  python web_client.py <host>      ví dụ: python web_client.py 127.0.0.1

Trình duyệt không mở được socket TCP thô, nên chương trình này đứng giữa:

    trình duyệt  <--- HTTP --->  web_client.py  <--- TCP, packet.py --->  server.py
                 (trong 1 máy)                   (qua mạng LAN)

Mỗi người chạy một web_client.py trên máy mình, giống như client.py. Server không biết
và không cần biết client nào dùng giao diện web.

    trình duyệt -> đây:  POST /api/<lệnh>, thân là danh sách JSON, ví dụ POST /api/pm ["an", "chào"]
    đây -> trình duyệt:  GET /events, một phản hồi HTTP không bao giờ kết thúc, có tin mới thì
                         ghi thêm vào. Chuẩn này tên là Server-Sent Events (SSE).
"""
import argparse
import json
import os
import secrets
import socket
import sys
import threading
import time
import webbrowser
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from client import Connection
from packet import (ADD, CHAT, CREATE, DELETE, ERROR, GROUP, GROUPS, KICK, LEAVE, LIST,
                    MAX_TEXT, MSG, NOTICE, OK, PM, PORT, PRIVATE, REGISTER, USERS, WELCOME)

WEB_PORT = 8000
MAX_BODY = 65536            # byte, thân lớn nhất của một yêu cầu HTTP
WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")

# Chỉ gửi đúng 3 file này, nên không ai xin được file khác như users.json.
PAGES = {
    "/":          ("index.html", "text/html; charset=utf-8"),
    "/style.css": ("style.css", "text/css; charset=utf-8"),
    "/app.js":    ("app.js", "text/javascript; charset=utf-8"),
}


class Bridge:
    """Đổi gói tin của server thành sự kiện cho trình duyệt, và đổi lệnh thành gói tin.

    Mọi sự kiện được giữ trong self.events. Trang web vừa mở (hoặc F5) được phát lại từ đầu
    nên tự dựng lại được màn hình.

    Có nhiều luồng cùng dùng: luồng mạng của Connection và mỗi yêu cầu HTTP một luồng.
    Vì vậy mọi hàm đụng tới dữ liệu chung đều phải giữ self.lock.
    """

    # lệnh -> (loại tin, số tham số). Riêng register, login, logout xử lý trong command().
    COMMANDS = {"pm": (PM, 2), "msg": (MSG, 2), "create": (CREATE, 1),
                "add": (ADD, 2), "kick": (KICK, 2), "leave": (LEAVE, 1),
                "delete": (DELETE, 1)}

    def __init__(self, host, port):
        self.lock = threading.Condition()   # vừa là khóa, vừa để đánh thức luồng đang chờ sự kiện
        self.conn = Connection(host, port, self.on_packet, self.on_status)
        self.connected = False
        self.me = None                      # tên mình, None = chưa đăng nhập
        self.ready = False                  # kết nối HIỆN TẠI đã đăng nhập xong chưa
        self.new_groups = []                # các gói GROUP đang nhận dở
        # Các yêu cầu đang chờ OK hoặc ERROR. TCP giữ đúng thứ tự và server xử lý lần lượt,
        # nên câu trả lời tới trước là của yêu cầu gửi trước.
        self.waiting = deque()              # (loại tin, dữ liệu kèm theo)
        self.message_id = 0
        self.run_id = secrets.token_hex(4)  # để nhận ra trang web còn mở từ lần chạy trước
        self.first = 0                      # số thứ tự của self.events[0]
        self.events = []
        self.reset()

    # ---------- Sự kiện gửi cho trình duyệt ----------

    def emit(self, event, **data):
        with self.lock:
            self.events.append(json.dumps({"type": event, "time": time.time(), **data}))
            self.lock.notify_all()

    def reset(self):
        """Quên hết sự kiện cũ, để người đăng nhập sau không thấy tin của người trước."""
        with self.lock:
            self.first += len(self.events)
            self.events = []
            self.me, self.ready = None, False
            self.emit("reset")
            self.emit("status", connected=self.connected,
                      server=f"{self.conn.host}:{self.conn.port}")

    def events_from(self, number, timeout):
        """Trả về (số thứ tự tiếp theo, [sự kiện]) kể từ number, chờ tối đa timeout giây."""
        with self.lock:
            self.lock.wait_for(lambda: self.first + len(self.events) > number, timeout)
            number = max(number, self.first)
            return self.first + len(self.events), self.events[number - self.first:]

    # ---------- Từ server ----------

    def on_status(self, text):
        print(f"({text})")
        with self.lock:
            connected = self.conn.sock is not None
            if connected == self.connected:
                return
            self.connected = connected
            if not connected:
                self.ready = False
                self.new_groups = []
                for kind, data in self.waiting:
                    if kind == PM:
                        self.emit("result", id=data, ok=False, text="mất kết nối, không rõ đã tới chưa")
                self.waiting.clear()
            self.emit("status", connected=connected, server=f"{self.conn.host}:{self.conn.port}")

    def on_packet(self, msg_type, fields):
        with self.lock:
            if not self.ready and msg_type not in (WELCOME, OK, ERROR):
                return                      # gói tới muộn của phiên vừa đăng xuất
            if msg_type == WELCOME:
                if self.me != fields[0]:
                    self.reset()
                self.me, self.ready = fields[0], True
                self.emit("welcome", name=self.me)
                self.refresh()
            elif msg_type == GROUP:
                self.new_groups.append({"name": fields[0], "admin": fields[1],
                                        "members": fields[2].split(", ")})
            elif msg_type == USERS:
                # refresh() hỏi GROUPS trước, LIST sau: USERS tới nghĩa là đã nhận đủ các GROUP.
                users = [{"name": name, "online": state == "online"}
                         for name, state in zip(fields[0::2], fields[1::2]) if name != self.me]
                self.emit("lists", users=users, groups=self.new_groups)
                self.new_groups = []
            elif msg_type == PRIVATE:
                self.add_message("user:" + fields[0], fields[0], fields[1])
            elif msg_type == CHAT:
                self.add_message("group:" + fields[0], fields[1], fields[2])
            elif msg_type == NOTICE:
                self.emit("notice", text=fields[0])
                self.refresh()              # có người vào/ra: hỏi lại danh sách
            elif msg_type == OK:
                self.on_ok(fields[0])
            elif msg_type == ERROR:
                self.on_error(fields[0], fields[1])

    def on_ok(self, text):
        kind, data = self.waiting.popleft() if self.waiting else (None, None)
        if kind == REGISTER:
            self.conn.login(*data)          # đăng ký xong thì đăng nhập luôn
        elif kind == PM:
            self.emit("result", id=data, ok=True)
        elif kind == CREATE:
            self.emit("notice", text=text)
            self.refresh()

    def on_error(self, code, text):
        kind, data = self.waiting[0] if self.waiting else (None, None)
        if code in ("BAD_LOGIN", "REPLACED"):
            self.reset()
            self.emit("auth_error", text=text)
        elif kind == REGISTER:
            self.waiting.popleft()
            self.emit("auth_error", text=text)
        elif kind == PM and code in ("USER_OFFLINE", "NO_USER"):
            self.waiting.popleft()
            self.emit("result", id=data, ok=False, text=text)
        else:
            if kind == CREATE and code in ("BAD_NAME", "NAME_TAKEN"):
                self.waiting.popleft()
            self.emit("error", text=text)

    def refresh(self):
        """Hỏi lại danh sách nhóm và danh sách người."""
        if self.conn.send(GROUPS):
            self.waiting.append((GROUPS, None))
        self.conn.send(LIST)

    # ---------- Từ trình duyệt ----------

    def add_message(self, chat, sender, text, state=""):
        """chat là "user:<tên>" hoặc "group:<tên nhóm>"."""
        self.message_id += 1
        self.emit("message", id=self.message_id, chat=chat, sender=sender, text=text, state=state)
        return self.message_id

    def command(self, name, args):
        """Thực hiện một lệnh. Trả về câu báo lỗi, hoặc None nếu đã gửi được cho server.

        Giữ khóa trong lúc gửi, nên câu trả lời của server chỉ được xử lý sau khi
        yêu cầu đã nằm trong self.waiting.
        """
        with self.lock:
            if name == "logout" and not args:
                self.logout()
                return None
            if name in ("register", "login") and len(args) == 2:
                if self.me:
                    return "bạn đang đăng nhập rồi"
                if name == "login":
                    sent = self.conn.login(*args)
                else:
                    sent = self.conn.send(REGISTER, *args)
                    if sent:
                        self.waiting.append((REGISTER, args))
                return None if sent else "chưa kết nối được server"

            msg_type, arg_count = self.COMMANDS.get(name, (None, None))
            if msg_type is None or len(args) != arg_count:
                return "lệnh không hợp lệ"
            if msg_type in (PM, MSG):
                # Server cấm ký tự điều khiển (xuống dòng, tab...), đổi hết thành dấu cách.
                text = "".join(" " if ord(c) < 32 or ord(c) == 127 else c for c in args[1]).strip()
                if not text:
                    return "tin nhắn đang trống"
                if len(text.encode("utf-8")) > MAX_TEXT:
                    return f"tin nhắn dài quá {MAX_TEXT} byte"
                args = [args[0], text]
            if not self.ready or not self.conn.send(msg_type, *args):
                return "đang mất kết nối, chưa gửi được"

            if msg_type == PM:
                # Server có trả lời cho PM nên biết được tin tới hay chưa. MSG thì không.
                number = self.add_message("user:" + args[0], self.me, args[1], state="sending")
                self.waiting.append((PM, number))
            elif msg_type == MSG:
                self.add_message("group:" + args[0], self.me, args[1])
            elif msg_type == CREATE:
                self.waiting.append((CREATE, None))
            return None

    def logout(self):
        """Giao thức không có lệnh đăng xuất: đóng kết nối, luồng mạng sẽ mở kết nối mới."""
        self.conn.account = self.conn.trying = None
        with self.conn.lock:
            if self.conn.sock:
                try:
                    self.conn.sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass                    # kết nối vừa đứt, luồng mạng sẽ tự dọn
        self.waiting.clear()
        self.reset()


class Handler(BaseHTTPRequestHandler):
    """Xử lý một yêu cầu HTTP của trình duyệt."""
    bridge = None                           # gán trong main()

    def allowed(self):
        """Chỉ nhận yêu cầu tới đúng địa chỉ trong máy, chặn trang web lạ trỏ tên miền về đây."""
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def reply(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        # Chỉ chạy script và CSS của chính trang này.
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src data:; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)

    def reply_json(self, status, data):
        self.reply(status, "application/json", json.dumps(data).encode("utf-8"))

    def do_GET(self):
        path = self.path.partition("?")[0]
        if not self.allowed():
            self.reply_json(403, {"error": "địa chỉ không hợp lệ"})
        elif path == "/events":
            self.stream_events()
        elif path in PAGES:
            name, content_type = PAGES[path]
            with open(os.path.join(WEB_DIR, name), "rb") as f:
                self.reply(200, content_type, f.read())
        else:
            self.reply_json(404, {"error": "không có trang này"})

    def do_POST(self):
        # Trang web lạ không gửi được kiểu application/json tới đây: trình duyệt sẽ hỏi trước
        # bằng một yêu cầu OPTIONS, mà chương trình này không trả lời loại đó.
        if not self.allowed() or self.headers.get("Content-Type") != "application/json":
            self.reply_json(403, {"error": "yêu cầu không hợp lệ"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 <= length <= MAX_BODY:
                raise ValueError("quá dài")
            args = json.loads(self.rfile.read(length))
            if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
                raise ValueError("phải là danh sách chuỗi")
            prefix, _, command = self.path.rpartition("/")
            error = self.bridge.command(command if prefix == "/api" else "", args)
        except ValueError as e:             # gồm cả JSON sai và chữ không đổi sang UTF-8 được
            error = f"dữ liệu không hợp lệ: {e}"
        self.reply_json(400 if error else 200, {"error": error})

    def stream_events(self):
        # Đứt giữa chừng thì trình duyệt tự nối lại và báo mã sự kiện cuối cùng nó đã nhận.
        run_id, _, last = self.headers.get("Last-Event-ID", "").partition("-")
        number = int(last) + 1 if run_id == self.bridge.run_id and last.isdecimal() else 0
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            while True:
                end, events = self.bridge.events_from(number, timeout=10)
                for i, event in enumerate(events, end - len(events)):
                    self.wfile.write(f"id: {self.bridge.run_id}-{i}\ndata: {event}\n\n".encode())
                if not events:
                    self.wfile.write(b":\n\n")      # dòng trống, để biết trang còn mở không
                number = end
        except OSError:
            pass                                    # trang web đã đóng

    def log_message(self, *args):
        pass                                # không in mỗi yêu cầu HTTP ra màn hình


class WebServer(ThreadingHTTPServer):
    daemon_threads = True
    # Python mặc định bật SO_REUSEADDR; trên Windows nó cho 2 chương trình chiếm chung 1 cổng.
    allow_reuse_address = os.name == "posix"


def open_web_server(port):
    """Mở cổng port, bận thì thử các cổng kế tiếp (khi chạy nhiều client trên một máy)."""
    for candidate in range(port, port + 20):
        try:
            # 127.0.0.1: chỉ máy này vào được, máy khác trong LAN thì không.
            return WebServer(("127.0.0.1", candidate), Handler)
        except OSError:
            continue
    sys.exit(f"các cổng {port}-{port + 19} đều bận, hãy chọn cổng khác bằng --web-port")


def main():
    parser = argparse.ArgumentParser(description="Client chat, giao diện web")
    parser.add_argument("host", help="địa chỉ server, ví dụ 127.0.0.1")
    parser.add_argument("--port", type=int, default=PORT, help="cổng của server chat")
    parser.add_argument("--web-port", type=int, default=WEB_PORT, help="cổng của trang web")
    parser.add_argument("--no-browser", action="store_true", help="không tự mở trình duyệt")
    args = parser.parse_args()

    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    web = open_web_server(args.web_port)
    Handler.bridge = Bridge(args.host, args.port)
    threading.Thread(target=Handler.bridge.conn.run, daemon=True).start()

    url = f"http://127.0.0.1:{web.server_address[1]}"
    print(f"Giao diện ở {url}   (dừng: Ctrl-C)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
