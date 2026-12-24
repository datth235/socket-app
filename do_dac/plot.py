"""
plot.py -- đọc results/*.csv, vẽ biểu đồ vào plots/ và in bảng tổng hợp.

Chạy:  python do_dac/plot.py        (cần: pip install matplotlib)

Mỗi điểm trên biểu đồ là trung bình của các lần chạy, vạch dọc là độ lệch chuẩn.
"""
import csv
import os
import statistics
import sys

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

APP = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
RESULTS = os.path.join(APP, "results")
PLOTS = os.path.join(APP, "plots")

BLUE, ORANGE, AQUA = "#257de0", "#f47230", "#00b894"
INK, MUTED, GRID = "#191919", "#666666", "#e6e6e6"

plt.rcParams.update({
    "font.family": "DejaVu Sans", "font.size": 10, "text.color": INK,
    "axes.edgecolor": GRID, "axes.labelcolor": MUTED, "axes.titlesize": 11,
    "axes.titleweight": "bold", "axes.titlelocation": "left",
    "axes.spines.top": False, "axes.spines.right": False,
    "axes.grid": True, "axes.axisbelow": True, "grid.color": GRID, "grid.linewidth": 0.8,
    "xtick.color": MUTED, "ytick.color": MUTED, "legend.frameon": False,
    "figure.dpi": 150, "savefig.bbox": "tight",
})


def read(name):
    with open(os.path.join(RESULTS, name), encoding="utf-8") as f:
        return list(csv.DictReader(f))


def group(rows, scenario, key):
    """{giá trị tham số: [các dòng của mọi lần chạy]}, sắp theo tham số."""
    result = {}
    for row in rows:
        if row["scenario"] == scenario:
            result.setdefault(float(row[key]), []).append(row)
    return dict(sorted(result.items()))


def mean_sd(rows, column):
    values = [float(row[column]) for row in rows]
    return statistics.mean(values), statistics.stdev(values) if len(values) > 1 else 0


def number(value):
    """1234.5 -> 1.234,5 theo cách viết tiếng Việt."""
    text = f"{value:,.0f}" if value >= 100 else f"{value:,.2f}".rstrip("0").rstrip(".")
    return text.replace(",", "_").replace(".", ",").replace("_", ".")


def line(ax, groups, column, color, label):
    """Vẽ một đường, chia đều các mức trên trục ngang."""
    stats = [mean_sd(rows, column) for rows in groups.values()]
    means = [m for m, _ in stats]
    ax.errorbar(range(len(stats)), means, yerr=[s for _, s in stats], color=color, linewidth=2,
                marker="o", markersize=6, capsize=3, elinewidth=1, label=label)
    return means


def label_points(ax, means, dy=8):
    for x, m in enumerate(means):
        ax.annotate(number(m), (x, m), textcoords="offset points", xytext=(0, dy),
                    ha="center", fontsize=8.5, color=INK)


def finish(ax, title, xlabel, ylabel, ticks, legend=True):
    ax.set_title(title, pad=12)
    ax.set_xlabel(xlabel)
    ax.set_ylabel(ylabel)
    ax.set_xticks(range(len(ticks)), [number(t) for t in ticks])
    ax.margins(x=0.08)
    ax.grid(axis="x", visible=False)
    if legend:
        ax.legend(loc="upper left", fontsize=9)


def save(fig, name):
    fig.tight_layout(w_pad=3)
    fig.savefig(os.path.join(PLOTS, name))
    plt.close(fig)
    print("đã vẽ", os.path.join("plots", name))


def latency_lines(ax, groups):
    line(ax, groups, "lat_p99_ms", ORANGE, "p99 (1% tin chậm nhất)")
    line(ax, groups, "lat_p95_ms", AQUA, "p95")
    label_points(ax, line(ax, groups, "lat_p50_ms", BLUE, "p50 (trung vị)"), dy=-14)


def plot_load(rows):
    for scenario, key, xlabel, name in (
            ("KB1a_so_client", "clients", "Số client N (mỗi client gửi 1 tin/s)", "kb1a_so_client.png"),
            ("KB1b_toc_do_gui", "rate", "Tốc độ gửi của mỗi client (tin/s), N = 100",
             "kb1b_toc_do_gui.png")):
        groups = group(rows, scenario, key)
        ticks = list(groups)
        fig, (a, b, c) = plt.subplots(1, 3, figsize=(14, 4))

        means = line(a, groups, "throughput_per_s", BLUE, "Đo được")
        theory = [mean_sd(g, "offered_per_s")[0] for g in groups.values()]
        a.plot(range(len(ticks)), theory, "--", color=MUTED, linewidth=1.5, label="Lý thuyết N(N−1)·r")
        a.set_yscale("log")
        a.margins(y=0.15)
        label_points(a, means)
        finish(a, "Thông lượng", xlabel, "Lượt giao tin/s (thang log)", ticks)

        latency_lines(b, groups)
        b.set_ylim(bottom=0)
        finish(b, "Độ trễ A → server → B", xlabel, "Độ trễ (ms)", ticks)

        line(c, groups, "bot_cpu_pct", ORANGE, "Bot (giả N client)")
        line(c, groups, "server_cpu_pct", BLUE, "Server")
        c.axhline(100, color=MUTED, linewidth=1, linestyle=":")
        c.annotate("100% = hết 1 nhân", (0, 100), textcoords="offset points", xytext=(0, 5),
                   fontsize=8.5, color=MUTED)
        c.set_ylim(0, 130)
        finish(c, "CPU đã dùng", xlabel, "% của một nhân CPU", ticks, legend=False)
        c.legend(loc="center left", fontsize=9)
        save(fig, name)


def plot_size(rows):
    groups = group(rows, "KB2_co_tin", "size")
    ticks = list(groups)
    fig, (a, b) = plt.subplots(1, 2, figsize=(9.5, 4))
    label_points(a, line(a, groups, "throughput_kB_per_s", BLUE, ""))
    a.set_ylim(bottom=0)
    a.margins(y=0.15)
    finish(a, "Dữ liệu giao được", "Cỡ tin (byte)", "kB/s", ticks, legend=False)
    latency_lines(b, groups)
    b.set_ylim(bottom=0)
    finish(b, "Độ trễ", "Cỡ tin (byte)", "Độ trễ (ms)", ticks)
    b.set_ylim(top=b.get_ylim()[1] * 1.35)
    save(fig, "kb2_co_tin.png")


def plot_network(rows):
    fig, (a, b) = plt.subplots(1, 2, figsize=(9.5, 4))

    groups = group(rows, "KB3a_tre", "delay_ms")
    ticks = list(groups)
    a.plot(range(len(ticks)), [2 * t for t in ticks], "--", color=MUTED, linewidth=1.5,
           label="Lý thuyết: 2 chặng × trễ")
    label_points(a, line(a, groups, "lat_mean_ms", BLUE, "Đo được (trung bình)"))
    a.set_ylim(bottom=0)
    a.margins(y=0.15)
    finish(a, "Ảnh hưởng của trễ đường truyền", "Trễ giả lập mỗi chiều (ms)", "Độ trễ (ms)", ticks)

    groups = group(rows, "KB3b_mat_goi", "loss_pct")
    latency_lines(b, groups)
    b.set_ylim(bottom=0)
    finish(b, "Ảnh hưởng của mất gói (trễ 25 ms mỗi chiều)", "Tỷ lệ mất gói mỗi chiều (%)",
           "Độ trễ (ms)", list(groups))
    save(fig, "kb3_mang_xau.png")


CASES = {
    "client_bi_kill": "Client bị kill -9",
    "client_bi_treo": "Client bị treo",
    "server_chet_3s": "Server chết 3 s",
    "dut_mang_2s": "Đứt mạng 2 s",
    "dut_mang_15s": "Đứt mạng 15 s",
}


def plot_disconnect(rows):
    by_case = {case: [r for r in rows if r["case"] == case] for case in CASES}
    fig, axes = plt.subplots(1, 3, figsize=(14, 3.6))
    recovering = ["server_chet_3s", "dut_mang_2s", "dut_mang_15s"]
    for ax, column, title, xlabel, cases in (
            (axes[0], "detect_s", "Thời gian phát hiện mất kết nối", "Giây, tính từ lúc sự cố", list(CASES)),
            (axes[1], "recover_s", "Thời gian khôi phục", "Giây, tính từ lúc hết sự cố", recovering),
            (axes[2], "success_pct", "Tỷ lệ tin đến nơi trong cả lần chạy", "%", recovering)):
        top = 0
        for y, case in enumerate(cases):
            values = [r for r in by_case[case] if r[column] != ""]
            if not values:
                ax.annotate("không mất kết nối", (0, y), xytext=(4, 0), va="center",
                            textcoords="offset points", fontsize=9, color=MUTED)
                continue
            m, s = mean_sd(values, column)
            ax.barh(y, m, xerr=s, height=0.5, color=BLUE,
                    error_kw={"ecolor": INK, "elinewidth": 1, "capsize": 3})
            ax.annotate(number(m), (m + s, y), xytext=(6, 0), va="center",
                        textcoords="offset points", fontsize=9)
            top = max(top, m + s)
        ax.set_yticks(range(len(cases)), [CASES[c] for c in cases])
        ax.tick_params(axis="y", labelcolor=INK, length=0)
        ax.set_ylim(len(cases) - 0.5, -0.5)
        ax.set_xlim(0, top * 1.2)
        ax.set_title(title, pad=10)
        ax.set_xlabel(xlabel)
        ax.grid(axis="y", visible=False)
    save(fig, "kb4_mat_ket_noi.png")


def print_tables(rows, disconnect):
    print("\n| Kịch bản | N | tin/s/client | Cỡ (B) | Trễ (ms) | Mất (%) | Thông lượng (tin/s) "
          "| p50 (ms) | p95 (ms) | p99 (ms) | Thành công (%) | CPU server (%) | CPU bot (%) |")
    print("|---" * 13 + "|")
    points = {}
    for row in rows:
        key = tuple(row[k] for k in ("scenario", "clients", "rate", "size", "delay_ms", "loss_pct"))
        points.setdefault(key, []).append(row)
    for key, group_rows in points.items():
        cells = [f"{number(m)} ± {number(s)}" for m, s in (
            mean_sd(group_rows, c) for c in ("throughput_per_s", "lat_p50_ms", "lat_p95_ms",
                                             "lat_p99_ms", "success_pct", "server_cpu_pct",
                                             "bot_cpu_pct"))]
        print("| " + " | ".join([*key, *cells]) + " |")

    print("\n| Sự cố | Phát hiện (s) | Khôi phục (s) | Tin gửi | Mất, người gửi biết "
          "| Mất, người gửi KHÔNG biết | Thành công (%) |")
    print("|---" * 7 + "|")
    for case, title in CASES.items():
        cells = []
        for column in ("detect_s", "recover_s", "sent", "lost_known", "lost_silent", "success_pct"):
            values = [r for r in disconnect if r["case"] == case and r[column] != ""]
            cells.append("{} ± {}".format(*map(number, mean_sd(values, column))) if values else "–")
        print(f"| {title} | " + " | ".join(cells) + " |")


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    os.makedirs(PLOTS, exist_ok=True)
    rows, disconnect = read("tai.csv"), read("mat_ket_noi.csv")
    plot_load(rows)
    plot_size(rows)
    plot_network(rows)
    plot_disconnect(disconnect)
    print_tables(rows, disconnect)


if __name__ == "__main__":
    main()
