"""
run.py -- chạy mọi kịch bản trong config.json, ghi kết quả vào ../results/.
Không gọi trực tiếp, hãy chạy:  bash do_dac/run.sh   (run.sh dựng mạng ảo trước)
"""
import argparse
import csv
import json
import os
import platform
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.dirname(HERE)
sys.path.insert(0, APP)
from accounts import Accounts  # noqa: E402
from packet import DEAD_AFTER, PING_EVERY, PORT  # noqa: E402

SERVER_IP = "10.0.0.1"
CLIENT_NS = os.environ["CLIENT_NS"]                 # pid giữ network namespace của client
IN_CLIENT = ["nsenter", "-t", CLIENT_NS, "-n"]      # chạy lệnh ở "máy" client
MESSAGE_GAP = 0.2


def set_network(delay_ms=0, loss_pct=0, seed=1):
    """Giả lập đường truyền xấu bằng tc netem, giống nhau ở cả hai chiều."""
    for prefix, dev in (([], "vs"), (IN_CLIENT, "vc")):
        subprocess.run([*prefix, "tc", "qdisc", "del", "dev", dev, "root"],
                       stderr=subprocess.DEVNULL)
        if delay_ms or loss_pct:
            subprocess.run([*prefix, "tc", "qdisc", "add", "dev", dev, "root", "netem",
                            "limit", "100000", "delay", f"{delay_ms}ms",
                            "loss", f"{loss_pct}%", "seed", str(seed)], check=True)


class Server:
    def __init__(self, accounts_path, log_path):
        self.accounts_path, self.log_path = accounts_path, log_path
        self.start()

    def start(self):
        self.log = open(self.log_path, "a", encoding="utf-8")
        self.process = subprocess.Popen(
            [sys.executable, os.path.join(APP, "server.py"), "--host", SERVER_IP,
             "--accounts", self.accounts_path], stdout=self.log, stderr=subprocess.STDOUT)
        while "đang nghe" not in open(self.log_path, encoding="utf-8").read().split("\n")[-2:][0]:
            if self.process.poll() is not None:
                raise RuntimeError(open(self.log_path, encoding="utf-8").read())
            time.sleep(0.05)

    def kill(self):
        self.process.kill()
        self.process.wait()
        self.log.close()


def write_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def run_load(config, accounts_path, tmp, out, only):
    """KB1, KB2, KB3.

    Lúc đo, log ghi vào thư mục tạm của Linux rồi mới chép sang results/. Nếu results/ nằm
    trên ổ Windows (/mnt/d) thì ghi mỗi dòng log mất cỡ mili giây và làm sai độ trễ đo được.
    """
    points = [(name, {**config["baseline"], **change})
              for name, changes in config["scenarios"].items() for change in changes
              if not only or name.startswith(only)]
    rows = []
    for run in range(1, config["runs"] + 1):            # vòng ngoài là lần chạy: nếu máy chậm dần
        for name, p in points:                          # theo thời gian thì mọi điểm cùng chịu
            label = f"{name}_n{p['clients']}_r{p['rate']}_s{p['size']}_d{p['delay_ms']}_l{p['loss_pct']}_run{run}"
            set_network(p["delay_ms"], p["loss_pct"], seed=run)
            log_path = os.path.join(tmp, label + ".log")
            server = Server(accounts_path, log_path)
            try:
                result = subprocess.run(
                    [*IN_CLIENT, sys.executable, os.path.join(HERE, "bot.py"),
                     "--host", SERVER_IP, "--port", str(PORT),
                     "--server-pid", str(server.process.pid),
                     "--clients", str(p["clients"]), "--size", str(p["size"]),
                     "--rate", str(p["rate"]), "--warmup", str(config["warmup_s"]),
                     "--duration", str(config["duration_s"]),
                     "--deadline", str(config["deadline_s"]), "--seed", str(run),
                     "--raw", os.path.join(out, "raw", label + ".csv.gz")],
                    check=True, stdout=subprocess.PIPE, text=True)
            finally:
                server.kill()
            if run == 1:                                # chỉ giữ log của lần chạy đầu
                shutil.copy(log_path, os.path.join(out, "logs"))
            os.remove(log_path)
            row = {"scenario": name, "run": run, "seed": run, **p, **json.loads(result.stdout)}
            rows.append(row)
            print(f"[{len(rows)}/{len(points) * config['runs']}] {label}: "
                  f"{row['throughput_per_s']} tin/s, p50 {row['lat_p50_ms']} ms, "
                  f"p99 {row['lat_p99_ms']} ms, {row['success_pct']}%, "
                  f"CPU server {row['server_cpu_pct']}% bot {row['bot_cpu_pct']}%", flush=True)
            write_csv(os.path.join(out, "tai.csv"), rows)
    set_network()


def start_peer(name, role, path):
    return subprocess.Popen(
        [*IN_CLIENT, sys.executable, os.path.join(HERE, "peer.py"), SERVER_IP, str(PORT), name, role],
        stdin=subprocess.PIPE, stdout=open(path, "w", encoding="utf-8"), text=True)


def events(path):
    with open(path, encoding="utf-8") as f:
        # dòng cuối có thể đang ghi dở
        return [json.loads(line) for line in f if line.endswith("\n")]


def wait_event(path, match, timeout):
    """Chờ tới khi file có sự kiện thỏa điều kiện, trả về sự kiện đó (None nếu hết giờ)."""
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for event in events(path):
            if match(event):
                return event
        time.sleep(0.1)
    return None


def run_disconnect(case, run, accounts_path, tmp, out):
    """KB4: một lần chạy của một kiểu mất kết nối."""
    rng = random.Random(run)
    base = os.path.join(tmp, f"KB4_{case}_run{run}")
    set_network()
    server = Server(accounts_path, base + "_server.log")
    receiver = start_peer("bot1", "nhan", base + "_nhan.jsonl")
    sender = None
    try:
        assert wait_event(base + "_nhan.jsonl", lambda e: e["event"] == "welcome", 10)
        sender = start_peer("bot0", "gui", base + "_gui.jsonl")
        assert wait_event(base + "_gui.jsonl", lambda e: e["event"] == "welcome", 10)
        sender.stdin.write("\n")
        sender.stdin.flush()
        # Sự cố xảy ra ở pha ngẫu nhiên so với chu kỳ PING.
        time.sleep(2 + rng.random() * PING_EVERY)

        fault = time.monotonic()
        row = {"case": case, "run": run, "seed": run}
        if case.startswith("client"):
            sender.send_signal(signal.SIGKILL if case == "client_bi_kill" else signal.SIGSTOP)
            seen = wait_event(base + "_nhan.jsonl",
                              lambda e: e["event"] == "notice" and "rời phòng" in e["text"], 20)
            row.update(detect_s=round(seen["t"] - fault, 3), recover_s="", sent="", received="",
                       lost_known="", lost_silent="", success_pct="")
            return row

        if case == "server_chet_3s":
            server.kill()
            time.sleep(3)
            back = time.monotonic()
            server.start()
        else:
            seconds = 2 if case == "dut_mang_2s" else 15
            set_network(loss_pct=100)
            time.sleep(seconds)
            back = time.monotonic()
            set_network()

        # Khôi phục xong = người nhận lại nhận được tin mới, tính từ lúc sự cố chấm dứt.
        first = wait_event(base + "_nhan.jsonl",
                           lambda e: e["event"] == "chat" and e["t"] > back, 40)
        time.sleep(3)                                   # chạy thêm để chắc là đã ổn định
        sender.kill()
        sender.wait()
        time.sleep(1)
        lost_link = [e["t"] for path in ("_gui.jsonl", "_nhan.jsonl") for e in events(base + path)
                     if e["event"] == "status" and "mất kết nối" in e["text"] and e["t"] > fault]
        got = {e["seq"] for e in events(base + "_nhan.jsonl") if e["event"] == "chat"}
        sends = [e for e in events(base + "_gui.jsonl") if e["event"] == "send"]
        row.update(
            detect_s=round(min(lost_link) - fault, 3) if lost_link else "",
            recover_s=round(first["t"] - back, 3),
            sent=len(sends), received=len(got),
            lost_known=sum(1 for e in sends if e["seq"] not in got and not e["ok"]),
            lost_silent=sum(1 for e in sends if e["seq"] not in got and e["ok"]),
            success_pct=round(100 * len(got) / len(sends), 2))
        return row
    finally:
        for process in (sender, receiver):
            if process:
                process.kill()
                process.wait()
        server.kill()
        set_network()
        for suffix in ("_server.log", "_gui.jsonl", "_nhan.jsonl"):
            if os.path.exists(base + suffix):
                shutil.copy(base + suffix, os.path.join(out, "logs"))


def write_environment(config, out):
    with open("/proc/cpuinfo") as f:
        cpu = next(line.split(":")[1].strip() for line in f if line.startswith("model name"))
    with open(os.path.join(out, "moi_truong.txt"), "w", encoding="utf-8") as f:
        f.write(f"Thời điểm đo : {time.strftime('%d/%m/%Y %H:%M')}\n"
                f"CPU          : {cpu}, {os.cpu_count()} luồng\n"
                f"Hệ điều hành : {platform.system()} {platform.release()}\n"
                f"Python       : {platform.python_version()}\n"
                f"Mạng         : 2 network namespace nối bằng veth, MTU 1500, giả lập bằng tc netem\n"
                f"Heartbeat    : PING mỗi {PING_EVERY} s, coi là chết sau {DEAD_AFTER} s im lặng\n"
                f"TCP_NODELAY  : bật ở cả hai phía\n"
                f"Cấu hình     : {json.dumps(config, ensure_ascii=False)}\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--quick", action="store_true", help="chạy thử nhanh, 1 lần mỗi điểm")
    parser.add_argument("--only", default="", help="chỉ chạy một kịch bản, ví dụ KB1 hoặc KB4")
    parser.add_argument("--out", default=os.path.join(APP, "results"))
    args = parser.parse_args()
    with open(os.path.join(HERE, "config.json"), encoding="utf-8") as f:
        config = json.load(f)
    if args.quick:
        config.update(runs=1, warmup_s=1, duration_s=3)
    for folder in ("raw", "logs"):
        os.makedirs(os.path.join(args.out, folder), exist_ok=True)
    write_environment(config, args.out)

    with tempfile.TemporaryDirectory() as tmp:
        accounts_path = os.path.join(tmp, "users.json")
        users = Accounts(accounts_path)
        for i in range(max(p.get("clients", 0) for points in config["scenarios"].values() for p in points)):
            users.add(f"bot{i}", "matkhau", n=2)        # n nhỏ: không đo phần băm mật khẩu
        users.save()

        if args.only != "KB4":
            run_load(config, accounts_path, tmp, args.out, args.only)
        if args.only in ("", "KB4"):
            rows = []
            for run in range(1, config["runs"] + 1):
                for case in config["KB4_mat_ket_noi"]:
                    rows.append(run_disconnect(case, run, accounts_path, tmp, args.out))
                    print("[KB4]", rows[-1], flush=True)
                    write_csv(os.path.join(args.out, "mat_ket_noi.csv"), rows)


if __name__ == "__main__":
    main()
