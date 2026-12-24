"""
test_web.py -- kiểm thử web_client.py: đóng vai trình duyệt, gửi HTTP và đọc sự kiện.

Chạy:  python -m unittest -v test_web

Dùng lại server tạm và client tối giản của test_chat.py, không đụng tới dữ liệu thật.
"""
import http.client
import json
import os
import subprocess
import sys
import time
import unittest

from packet import CHAT, MSG, PM, PRIVATE
from test_chat import HERE, Peer, Server, free_port


class Browser:
    """Một web_client.py thật, cùng với kết nối đọc sự kiện của nó."""

    def __init__(self, server):
        self.port = free_port()
        self.process = subprocess.Popen(
            [sys.executable, os.path.join(HERE, "web_client.py"), "127.0.0.1", "--no-browser",
             "--port", str(server.port), "--web-port", str(self.port)],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                self.open()
                break
            except OSError:
                time.sleep(0.05)
        self.wait("status", connected=True)

    def open(self, last_id=None):
        """Mở luồng sự kiện, giống như tải lại trang (hoặc nối lại nếu có last_id)."""
        self.stream = http.client.HTTPConnection("127.0.0.1", self.port, timeout=15)
        self.stream.request("GET", "/events", headers={"Last-Event-ID": last_id} if last_id else {})
        self.events = self.stream.getresponse()
        self.last_id = None

    def next(self):
        while True:
            line = self.events.readline().decode().strip()
            if line.startswith("id: "):
                self.last_id = line[4:]
            elif line.startswith("data: "):
                return json.loads(line[6:])

    def wait(self, kind, **expected):
        """Đọc tới khi gặp sự kiện loại kind có các giá trị mong đợi."""
        while True:
            event = self.next()
            if event["type"] == kind and all(event.get(k) == v for k, v in expected.items()):
                return event

    def request(self, method, path, body=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        conn.request(method, path, body, headers or {})
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, data

    def call(self, command, *args):
        """Trả về câu báo lỗi, None nếu lệnh đã gửi đi."""
        _, data = self.request("POST", "/api/" + command, json.dumps(args),
                               {"Content-Type": "application/json"})
        return json.loads(data)["error"]

    def login(self, name):
        assert self.call("login", name, "mk_" + name) is None
        self.wait("welcome", name=name)
        return self.wait("lists")

    def close(self):
        self.stream.close()
        self.events.close()
        self.process.kill()
        self.process.wait()


class TestWeb(unittest.TestCase):
    def setUp(self):
        self.server = Server(("an", "binh", "chi"))
        self.addCleanup(self.server.stop)

    def browser(self):
        browser = Browser(self.server)
        self.addCleanup(browser.close)
        return browser

    def peer(self, name):
        peer = Peer(self.server, name)
        self.addCleanup(peer.sock.close)
        return peer

    def test_register_then_logged_in(self):
        web = self.browser()
        self.assertIsNone(web.call("register", "dat", "matkhau"))
        web.wait("welcome", name="dat")
        names = [user["name"] for user in web.wait("lists")["users"]]
        self.assertEqual(names, ["an", "binh", "chi"])      # không có chính mình

    def test_auth_errors(self):
        web = self.browser()
        web.call("register", "an", "matkhau")
        self.assertIn("đã có người dùng", web.wait("auth_error")["text"])
        web.call("login", "an", "sai")
        self.assertIn("sai tên hoặc mật khẩu", web.wait("auth_error")["text"])
        web.login("an")

    def test_commands_need_login(self):
        self.assertIsNotNone(self.browser().call("pm", "an", "hi"))

    def test_private_message(self):
        web = self.browser()
        web.login("an")
        web.call("pm", "chi", "có đó không")
        message = web.wait("message", chat="user:chi", state="sending")
        result = web.wait("result", id=message["id"])
        self.assertFalse(result["ok"])                      # chi đang offline
        binh = self.peer("binh")
        web.wait("notice", text="binh đã online")
        web.call("pm", "binh", "xin\nchào")
        message = web.wait("message", chat="user:binh", sender="an")
        self.assertTrue(web.wait("result", id=message["id"])["ok"])
        self.assertEqual(binh.recv(), (PRIVATE, ["an", "xin chào"]))
        binh.send(PM, "an", "<b>chào</b>")
        self.assertEqual(web.wait("message", sender="binh")["text"], "<b>chào</b>")

    def test_group(self):
        web = self.browser()
        binh = self.peer("binh")
        web.login("an")
        self.assertIsNone(web.call("create", "doan"))
        group = {"name": "doan", "admin": "an", "members": ["an"]}
        web.wait("lists", groups=[group])
        web.call("create", "doan")
        web.wait("error")
        web.call("add", "doan", "binh")
        web.wait("lists", groups=[{**group, "members": ["an", "binh"]}])
        while binh.recv()[1] != ["[doan] an đã thêm binh"]:
            pass
        web.call("msg", "doan", "chào nhóm")
        self.assertEqual(binh.recv(), (CHAT, ["doan", "an", "chào nhóm"]))
        binh.send(MSG, "doan", "chào an")
        web.wait("message", chat="group:doan", sender="binh", text="chào an")
        web.call("kick", "doan", "binh")
        web.wait("lists", groups=[group])
        web.call("leave", "doan")
        web.wait("lists", groups=[])

    def test_delete_group(self):
        an, binh = self.browser(), self.browser()
        an.login("an")
        binh.login("binh")
        an.call("create", "doan")
        an.call("add", "doan", "binh")
        an.call("add", "doan", "chi")                       # thêm liền nhiều người
        group = {"name": "doan", "admin": "an", "members": ["an", "binh", "chi"]}
        an.wait("lists", groups=[group])
        binh.wait("lists", groups=[group])
        self.assertIsNone(binh.call("delete", "doan"))      # gửi được nhưng server từ chối
        self.assertIn("chỉ admin", binh.wait("error")["text"])
        self.assertIsNone(an.call("delete", "doan"))
        for web in (an, binh):
            web.wait("notice", text="[doan] an đã xóa nhóm")
            web.wait("lists", groups=[])

    def test_reload_replays_and_resume_does_not(self):
        web = self.browser()
        web.login("an")
        web.call("pm", "chi", "một")
        web.wait("result")
        last = web.last_id
        web.stream.close()
        web.open()                                          # F5: nhận lại từ đầu
        self.assertEqual(web.next()["type"], "reset")
        web.wait("message", text="một")
        web.stream.close()
        web.open(last)                                      # nối lại: chỉ nhận tin mới
        web.call("pm", "chi", "hai")
        self.assertEqual(web.next()["text"], "hai")
        web.stream.close()
        web.open("lanchaytruoc-99")                         # trang còn mở từ lần chạy trước
        self.assertEqual(web.next()["type"], "reset")

    def test_logout_forgets_messages(self):
        web = self.browser()
        web.login("an")
        web.call("pm", "chi", "bí mật")
        web.wait("result")
        self.assertIsNone(web.call("logout"))
        web.wait("reset")
        web.wait("status", connected=False)
        web.wait("status", connected=True)
        web.login("binh")
        web.stream.close()
        web.open()
        while (event := web.next())["type"] != "lists":
            self.assertNotEqual(event["type"], "message")

    def test_server_restart(self):
        web = self.browser()
        web.login("an")
        self.server.stop()
        web.wait("status", connected=False)
        self.assertIn("mất kết nối", web.call("pm", "chi", "hi"))
        self.server.start()
        web.wait("welcome", name="an")                      # tự đăng nhập lại
        web.wait("lists")

    def test_login_elsewhere(self):
        web = self.browser()
        web.login("an")
        self.peer("an")
        web.wait("reset")
        self.assertIn("nơi khác", web.wait("auth_error")["text"])

    def test_http_is_restricted(self):
        web = self.browser()
        json_type = {"Content-Type": "application/json"}
        self.assertEqual(web.request("GET", "/")[0], 200)
        for path in ("/users.json", "/../users.json", "/web_client.py"):
            self.assertEqual(web.request("GET", path)[0], 404)
        self.assertEqual(web.request("GET", "/", headers={"Host": "la.example"})[0], 403)
        self.assertEqual(web.request("POST", "/api/logout", "[]")[0], 403)
        for body in ("{}", "[1]", "khong phai json", '["\\ud800", "x"]'):
            self.assertEqual(web.request("POST", "/api/login", body.encode(), json_type)[0], 400)
        web.login("an")                                     # chương trình vẫn chạy bình thường


if __name__ == "__main__":
    unittest.main()
