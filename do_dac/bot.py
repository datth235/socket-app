"""
bot.py -- giả làm N client cùng chat nhóm rồi đo. Được run.py gọi, in kết quả dạng JSON.

Mỗi tin mang sẵn thời điểm gửi: "người_gửi|số_thứ_tự|thời_điểm_gửi|xxxx...".
Bên nhận lấy giờ hiện tại trừ đi là ra độ trễ. Làm vậy đúng vì mọi client nằm chung
một tiến trình, tức là chung một đồng hồ.
"""
import argparse
import csv
import gc
import gzip
import json
import os
import random
import selectors
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from packet import CHAT, LOGIN, MSG, PING, PING_EVERY, WELCOME, PacketReader, pack  # noqa: E402

MAX_RAW_ROWS = 20000        # số dòng thô tối đa lưu cho mỗi lần chạy


def cpu_seconds(pid):
    """Tổng thời gian CPU (giây) một tiến trình đã dùng, đọc từ /proc của Linux."""
    with open(f"/proc/{pid}/stat") as f:
        fields = f.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def percentile(ordered, p):
    return ordered[min(len(ordered) - 1, int(len(ordered) * p / 100))]


def login_all(args):
    socks, readers = [], []
    for i in range(args.clients):
        sock = socket.create_connection((args.host, args.port), timeout=30)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock.sendall(pack(LOGIN, f"bot{i}", "matkhau"))
        reader, done = PacketReader(), False
        while not done:
            data = sock.recv(65536)
            if data == b"":
                raise RuntimeError("server đóng kết nối khi đăng nhập")
            reader.feed(data)
            while (packet := reader.next_packet()) is not None:
                done = done or packet[0] == WELCOME
        socks.append(sock)
        readers.append(reader)
    return socks, readers


class Receiver(threading.Thread):
    """Luồng nhận: ghi lại (người gửi, số thứ tự, người nhận, lúc gửi, lúc nhận)."""

    def __init__(self, socks, readers):
        super().__init__(daemon=True)
        self.records, self.disconnects, self.stop = [], 0, False
        self.selector = selectors.DefaultSelector()
        for i, (sock, reader) in enumerate(zip(socks, readers)):
            self.selector.register(sock, selectors.EVENT_READ, (i, reader))

    def run(self):
        while not self.stop:
            for key, _ in self.selector.select(0.2):
                me, reader = key.data
                try:
                    data = key.fileobj.recv(65536)
                except OSError:
                    data = b""
                now = time.perf_counter()
                if data == b"":
                    self.disconnects += 1
                    self.selector.unregister(key.fileobj)
                    continue
                reader.feed(data)
                while (packet := reader.next_packet()) is not None:
                    if packet[0] == CHAT:
                        sender, seq, sent_at, _ = packet[1][1].split("|", 3)
                        self.records.append((int(sender), int(seq), me, float(sent_at), now))


def make_schedule(args, rng):
    """Mỗi client gửi đều đặn, nhưng lệch pha ngẫu nhiên để không gửi cùng một lúc."""
    total = args.warmup + args.duration
    schedule = []
    for i in range(args.clients):
        at, seq = rng.random() / args.rate, 0
        while at < total:
            schedule.append((at, i, seq))
            at += 1 / args.rate
            seq += 1
        for k in range(int((total + args.deadline) / PING_EVERY) + 1):
            schedule.append((k * PING_EVERY + rng.random() * 0.1, i, None))     # None = PING
    return sorted(schedule, key=lambda item: item[0])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", required=True)
    parser.add_argument("--port", type=int, required=True)
    parser.add_argument("--server-pid", type=int, required=True)
    parser.add_argument("--clients", type=int, required=True)
    parser.add_argument("--size", type=int, required=True)
    parser.add_argument("--rate", type=float, required=True)
    parser.add_argument("--warmup", type=float, required=True)
    parser.add_argument("--duration", type=float, required=True)
    parser.add_argument("--deadline", type=float, required=True)
    parser.add_argument("--seed", type=int, required=True)
    parser.add_argument("--raw", required=True, help="file .csv.gz lưu độ trễ từng tin")
    args = parser.parse_args()
    rng = random.Random(args.seed)

    socks, readers = login_all(args)
    time.sleep(1)                           # đợi các thông báo "đã vào phòng" trôi hết
    gc.disable()                            # tránh bộ dọn rác chen ngang lúc đo
    receiver = Receiver(socks, readers)
    receiver.start()

    schedule = make_schedule(args, rng)
    start = time.perf_counter()
    window = (start + args.warmup, start + args.warmup + args.duration)
    sent, late, send_errors, cpu = [], [], 0, {}
    expected_each = args.clients - 1

    def mark_cpu(now):
        if "s0" not in cpu and now >= window[0]:
            cpu.update(s0=cpu_seconds(args.server_pid), b0=cpu_seconds(os.getpid()), t0=now)
        if "s1" not in cpu and now >= window[1]:
            cpu.update(s1=cpu_seconds(args.server_pid), b1=cpu_seconds(os.getpid()), t1=now)

    finished_at = None
    for at, i, seq in schedule:
        while (now := time.perf_counter()) < start + at:
            mark_cpu(now)
            # Gửi xong và đã nhận đủ thì khỏi chờ hết hạn.
            if now > window[1] and len(receiver.records) >= sum(1 for _ in sent) * expected_each:
                finished_at = now
                break
            time.sleep(min(0.05, start + at - now))
        if finished_at:
            break
        mark_cpu(now)
        try:
            if seq is None:
                socks[i].sendall(pack(PING))
                continue
            now = time.perf_counter()
            text = f"{i}|{seq}|{now:.7f}|"
            socks[i].sendall(pack(MSG, text.ljust(args.size, "x")))
            sent.append((i, seq, now))
            late.append(now - (start + at))
        except OSError:
            send_errors += 1
    time.sleep(0.3)
    receiver.stop = True
    receiver.join()

    # Chỉ tính các tin GỬI trong khoảng đo (bỏ giai đoạn khởi động).
    measured = {(i, seq) for i, seq, at in sent if window[0] <= at < window[1]}
    rows = [r for r in receiver.records if (r[0], r[1]) in measured]
    latency = sorted((r[4] - r[3]) * 1000 for r in rows)
    on_time = sum(1 for ms in latency if ms <= args.deadline * 1000)
    in_window = sum(1 for r in receiver.records if window[0] <= r[4] < window[1])
    expected = len(measured) * expected_each
    seconds = cpu["t1"] - cpu["t0"]
    late.sort()

    sample = rows if len(rows) <= MAX_RAW_ROWS else rng.sample(rows, MAX_RAW_ROWS)
    with gzip.open(args.raw, "wt", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["sender", "seq", "receiver", "latency_ms"])
        for sender, seq, me, sent_at, got_at in sorted(sample):
            writer.writerow([sender, seq, me, f"{(got_at - sent_at) * 1000:.4f}"])

    print(json.dumps({
        "sent": len(measured),
        "expected": expected,
        "received": len(rows),
        "success_pct": round(100 * on_time / expected, 4),
        "offered_per_s": round(expected / args.duration, 2),
        "throughput_per_s": round(in_window / args.duration, 2),
        "throughput_kB_per_s": round(in_window * args.size / args.duration / 1000, 2),
        "lat_mean_ms": round(sum(latency) / len(latency), 4),
        "lat_p50_ms": round(percentile(latency, 50), 4),
        "lat_p95_ms": round(percentile(latency, 95), 4),
        "lat_p99_ms": round(percentile(latency, 99), 4),
        "lat_max_ms": round(latency[-1], 4),
        "server_cpu_pct": round(100 * (cpu["s1"] - cpu["s0"]) / seconds, 1),
        "bot_cpu_pct": round(100 * (cpu["b1"] - cpu["b0"]) / seconds, 1),
        "bot_send_late_p99_ms": round(percentile(late, 99) * 1000, 3),
        "disconnects": receiver.disconnects,
        "send_errors": send_errors,
    }))


if __name__ == "__main__":
    main()
