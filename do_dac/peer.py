"""
peer.py -- một client thật (dùng lớp Connection của client.py) cho kịch bản KB4.

    python peer.py <host> <port> <tên> gui     gửi 5 tin/giây, nội dung là số thứ tự
    python peer.py <host> <port> <tên> nhan    chỉ nhận

In mỗi sự kiện một dòng JSON kèm thời điểm. time.monotonic() trên Linux là đồng hồ chung
của cả máy nên so được giữa các tiến trình.
"""
import json
import os
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from client import Connection  # noqa: E402
from packet import CHAT, MSG, NOTICE, WELCOME  # noqa: E402

SEND_EVERY = 0.2


def emit(event, **data):
    print(json.dumps({"t": time.monotonic(), "event": event, **data}), flush=True)


def on_packet(msg_type, fields):
    if msg_type == WELCOME:
        emit("welcome")
    elif msg_type == CHAT:
        emit("chat", seq=int(fields[1]))
    elif msg_type == NOTICE:
        emit("notice", text=fields[0])


def main():
    host, port, name, role = sys.argv[1], int(sys.argv[2]), sys.argv[3], sys.argv[4]
    conn = Connection(host, port, on_packet, lambda text: emit("status", text=text))
    threading.Thread(target=conn.run, daemon=True).start()
    while conn.sock is None:
        time.sleep(0.01)
    conn.login(name, "matkhau")
    while conn.account is None:
        time.sleep(0.01)

    if role == "nhan":
        while True:
            time.sleep(1)
    sys.stdin.readline()                    # chờ run.py ra lệnh bắt đầu gửi
    seq, start = 0, time.monotonic()
    while True:
        emit("send", seq=seq, ok=conn.send(MSG, str(seq)))
        seq += 1
        time.sleep(max(0, start + seq * SEND_EVERY - time.monotonic()))


if __name__ == "__main__":
    main()
