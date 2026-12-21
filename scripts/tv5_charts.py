import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path

import matplotlib.dates as md
import matplotlib.pyplot as plt

p = Path("docs/tv5/measurements")
data = list(csv.DictReader((p / "batches.csv").read_text().splitlines()))[:5]
fig, axes = plt.subplots(2, 2, figsize=(12, 7.6), layout="constrained")
c = "#115e59"
b = "#31547a"
red = "#b54708"
x = list(range(5))
for a in axes.flat:
    a.spines[["top", "right", "left", "bottom"]].set_visible(False)
    a.grid(axis="y", alpha=0.19)
    a.set_axisbelow(True)
    a.tick_params(length=0, pad=6)
    a.set_ylim(bottom=0)
for a in axes[0]:
    a.set_xticks(x, [1, 5, 10, 20, 50])
    a.set_xlabel("Tài liệu mỗi lô")
a = axes[0, 0]
a.set_title("Thông lượng (tài liệu/phút)", loc="left", weight="bold")
bars = a.bar(x, [float(r["docs_min"]) for r in data], color=c, width=0.64)
a.bar_label(bars, fmt="%.2f", padding=3)
a.set_ylim(0, 31)
a = axes[0, 1]
a.set_title(
    "Độ trễ từ lúc gọi API đến khi đọc kết quả (giây)", loc="left", weight="bold"
)
for name, color in [("p50", b), ("p95", red)]:
    a.plot(
        x,
        [float(r[name + "_s"]) for r in data],
        marker="o",
        label=name,
        color=color,
        linewidth=2,
    )
a.legend(frameon=False)
a.set_ylim(0, 40)
ms = list(csv.DictReader((p / "metrics.csv").read_text().splitlines()))
for a, title, vals in [
    (
        axes[1, 0],
        "Số Lambda chạy song song cao nhất mỗi phút",
        [
            ("vi-ocr ConcurrentExecutions", "VietOCR", c),
            ("workflow-starter ConcurrentExecutions", "Starter", b),
        ],
    ),
    (
        axes[1, 1],
        "Hàng đợi SQS chính (thông điệp)",
        [
            ("processing_queue ApproximateNumberOfMessagesNotVisible", "Đang xử lý", b),
            ("processing_queue ApproximateNumberOfMessagesVisible", "Chờ nhận", red),
        ],
    ),
]:
    a.set_title(title, loc="left", weight="bold")
    for name, label, color in vals:
        points = [
            (
                datetime.fromisoformat(m["minute_utc"]).astimezone(
                    timezone(timedelta(hours=7))
                ),
                float(m["value"]),
            )
            for m in ms
            if m["metric"] == name
        ]
        a.scatter(*zip(*points), color=color, label=label, s=38)
    a.xaxis.set_major_formatter(
        md.DateFormatter("%H:%M", tz=timezone(timedelta(hours=7)))
    )
    a.set_xlabel("Giờ Việt Nam · 20/12/2026")
    a.set_ylim(-0.1, 8 if a == axes[1, 0] else 2)
    a.set_yticks([0, 2, 4, 6] if a == axes[1, 0] else [0, 1])
    a.legend(frameon=False, ncol=2, loc="upper center")
fig.savefig(p / "load.png", dpi=160)
