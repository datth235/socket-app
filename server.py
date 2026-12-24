"""
server.py -- server chat nhiều người, 1 luồng, dùng select().
Dựa theo selectserver.c (Beej mục 7.3), thêm gói tin có độ dài (mục 7.6).

Chạy:  python server.py        (dừng: Ctrl-C)
"""
import os
import select
import socket
import sys

from packet import PORT, PacketReader, pack

HOST = ""       # rỗng = nghe trên mọi card mạng, để máy khác trong LAN gọi vào được


class Client:
    """Trạng thái của một kết nối."""

    def __init__(self, addr):
        self.addr = addr
        self.name = ""                  # rỗng = chưa gửi gói vào phòng
        self.reader = PacketReader()    # mỗi client một bộ đệm riêng


clients = {}    # socket kết nối -> Client


def make_listener():
    """socket -> bind -> listen"""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)    # IPv4, TCP
    if os.name == "posix":
        # Linux: tránh lỗi "Address already in use" khi chạy lại server.
        # Windows không cần, và ở đó tùy chọn này còn cho 2 server chiếm chung 1 cổng.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind((HOST, PORT))
    listener.listen()
    return listener


def broadcast(name, text, exclude=None):
    """Gửi cho mọi người đã vào phòng, trừ socket exclude."""
    data = pack(name, text)
    for sock, client in clients.items():
        if sock is exclude or not client.name:
            continue
        try:
            sock.sendall(data)
        except OSError as e:
            # Không xóa ở đây: select() vòng sau sẽ báo kết nối này hỏng.
            print(f"server: gửi cho {client.name} lỗi: {e}")


def drop_client(sock, reason):
    """Đóng một kết nối và báo cho những người còn lại."""
    client = clients.pop(sock)
    sock.close()
    print(f"server: {client.name or client.addr} rời phòng: {reason}")
    if client.name:
        broadcast("*", f"{client.name} đã rời phòng")


def handle_new_connection(listener):
    sock, addr = listener.accept()      # socket MỚI, dành riêng cho client này
    clients[sock] = Client(addr)
    print(f"server: kết nối mới từ {addr[0]}:{addr[1]}")


def handle_client_data(sock):
    client = clients[sock]
    try:
        data = sock.recv(4096)
    except OSError as e:
        drop_client(sock, f"lỗi recv: {e}")
        return
    if data == b"":
        drop_client(sock, "client đóng kết nối (FIN)")
        return

    client.reader.feed(data)
    try:
        # Một lần recv() có thể chứa 0, 1 hoặc nhiều gói hoàn chỉnh.
        while (packet := client.reader.next_packet()) is not None:
            handle_packet(sock, client, *packet)
    except ValueError as e:
        drop_client(sock, f"gói tin sai: {e}")


def handle_packet(sock, client, name, text):
    if not client.name:
        # Gói đầu tiên: ghi nhận tên.
        if not name or "\ufffd" in name:
            raise ValueError("tên không hợp lệ")
        client.name = name
        print(f"server: {client.addr[0]}:{client.addr[1]} vào phòng với tên {name}")
        broadcast("*", f"{name} đã vào phòng", exclude=sock)
    else:
        # Dùng tên server đã ghi, không tin tên trong gói: client có thể mạo danh.
        print(f"server: [{client.name}] {text}")
        # Nội dung không phải UTF-8 bị thay ký tự nên có thể dài ra, pack() sẽ báo ValueError.
        broadcast(client.name, text, exclude=sock)


def main():
    # Để log tiếng Việt và hiện ngay, kể cả khi ghi ra file.
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)
    listener = make_listener()
    print(f"server: đang nghe ở cổng {PORT}...")

    while True:
        # Ngủ tới khi có socket nào đó đọc được. Hết 1 giây thì lặp lại,
        # nhờ vậy Ctrl-C trên Windows có tác dụng.
        readable, _, _ = select.select([listener, *clients], [], [], 1.0)
        for sock in readable:
            if sock is listener:
                handle_new_connection(listener)
            else:
                handle_client_data(sock)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("server: dừng")
