"""
client.py -- client chat dòng lệnh.

Chạy:   python client.py <host> <tên>      ví dụ: python client.py 127.0.0.1 dat
Thoát:  /quit

Client phải làm 2 việc cùng lúc: chờ bàn phím và chờ tin từ server.
Bản C dùng poll() cho cả hai, nhưng select() trên Windows chỉ nhận socket,
không nhận bàn phím. Vì vậy ở đây dùng 2 luồng (thread):
    - luồng chính: đọc bàn phím rồi gửi
    - luồng phụ:   nhận tin rồi in ra
"""
import os
import socket
import sys
import threading

from packet import DATA_MAX, NAME_LEN, PORT, PacketReader, pack


def receive_loop(sock):
    """Luồng phụ: nhận và in tin cho tới khi mất kết nối."""
    reader = PacketReader()
    try:
        while (data := sock.recv(4096)) != b"":
            reader.feed(data)
            while (packet := reader.next_packet()) is not None:
                name, text = packet
                print(f"[{name}] {text}")
    except (OSError, ValueError) as e:
        print(f"(lỗi: {e})")

    print("(mất kết nối với server)")
    os._exit(1)     # thoát cả chương trình, vì luồng chính đang kẹt chờ bàn phím


def main():
    sys.stdout.reconfigure(encoding="utf-8", line_buffering=True)

    if len(sys.argv) != 3:
        sys.exit("cách dùng: python client.py <host> <tên>")
    host, name = sys.argv[1], sys.argv[2]
    if not 1 <= len(name.encode("utf-8")) <= NAME_LEN:
        sys.exit(f"tên phải dài 1-{NAME_LEN} byte (chữ có dấu tốn 2-3 byte)")

    try:
        sock = socket.create_connection((host, PORT))   # socket() + connect()
    except OSError as e:
        sys.exit(f"không kết nối được: {e}")

    sock.sendall(pack(name, ""))        # gói "vào phòng"
    print("Đã vào phòng. Gõ tin rồi Enter; /quit để thoát.")

    # daemon=True: luồng chính kết thúc thì luồng này tự dừng theo
    threading.Thread(target=receive_loop, args=(sock,), daemon=True).start()

    while True:
        try:
            line = input()
        except (EOFError, KeyboardInterrupt):       # Ctrl-D, Ctrl-Z hoặc Ctrl-C
            break
        if line == "/quit":
            break
        if not line:
            continue
        if len(line.encode("utf-8")) > DATA_MAX:
            print(f"(tin dài quá {DATA_MAX} byte, không gửi)")
            continue
        try:
            sock.sendall(pack(name, line))
        except OSError as e:
            print(f"(không gửi được: {e})")
            break
    # Chương trình kết thúc thì hệ điều hành tự đóng socket và gửi FIN cho server.


if __name__ == "__main__":
    main()
