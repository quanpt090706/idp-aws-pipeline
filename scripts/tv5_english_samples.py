"""Generate exactly twenty anonymous one-page inputs and their answer key offline."""

import datetime
import json
from pathlib import Path

import pymupdf as pdf

dest = Path("tests/samples/ocr/tv5_english")
dest.mkdir(parents=True, exist_ok=True)
truth = {}
names = [
    "Alex Example",
    "Sam Sample",
    "Casey Demo",
    "Jamie Example",
    "Avery Sample",
    "Taylor Demo",
    "Morgan Example",
    "Robin Sample",
    "Skyler Demo",
    "Reese Example",
]
vendors = [
    "Ocean Paper",
    "Maple Studio",
    "Cloud Tools",
    "Delta Books",
    "Cedar Cafe",
    "North Supplies",
    "West Trading",
    "River Stationery",
    "Amber Printing",
    "Hill Services",
]
for i in range(10):
    for kind in ("invoice", "transcript"):
        key = f"{kind}-{i + 1:02d}"
        doc = pdf.open()
        page = doc.new_page(width=612, height=792)

        def line(x, y, t, size=13, bold=False):
            page.insert_text(
                (x, y), t, fontsize=size, fontname="hebo" if bold else "helv"
            )

        def grid(xs, top, rows):
            for a, row in enumerate(rows):
                y = top + a * 36
                for j, cell in enumerate(row):
                    page.draw_rect(pdf.Rect(xs[j], y, xs[j + 1], y + 36), width=0.8)
                    line(xs[j] + 6, y + 23, str(cell), 12, a == 0)

        if kind == "invoice":
            day = datetime.date(2025, i + 1, 15 + i)
            style = ["%m/%d/%Y", "%Y-%m-%d", "%d-%b-%Y", "%B %d, %Y", "%d/%m/%Y"][i % 5]
            num = f"INV-{7301 + i}"
            amount = 100 + i * 20
            curr = "GBP" if i in [2, 7] else "USD"
            symbol = "£" if curr == "GBP" else "$"
            line(42, 58, "INVOICE", 24, True)
            line(42, 108, vendors[i], 19, True)
            line(42, 134, "100 Demo Road, Sample City")
            line(340, 100, "Invoice Number: " + num)
            line(340, 128, "Invoice Date: " + day.strftime(style))
            line(42, 185, "Bill to: Example Customer")
            line(42, 213, "Payment Terms: Net 30")
            grid(
                [42, 284, 358, 470, 570],
                250,
                [
                    ["Description", "Quantity", "Unit Price", "Amount"],
                    [
                        "Office supplies",
                        "2",
                        f"{symbol}{amount // 2}.00",
                        f"{symbol}{amount}.00",
                    ],
                ],
            )
            for j, (label, n) in enumerate(
                [
                    ("Subtotal", amount),
                    ("Tax", amount // 10),
                    ("Total", amount + amount // 10),
                ]
            ):
                line(344, 380 + j * 36, label, 15, j == 2)
                line(464, 380 + j * 36, f"{symbol}{n}.00", 15, j == 2)
            line(344, 492, "Currency: " + curr)
            expected = dict(
                invoice_number=num,
                vendor_name=vendors[i],
                invoice_date=day.isoformat(),
                currency=curr,
                total_amount=amount + amount // 10,
            )
        else:
            sid = f"ST-{8100 + i}"
            gpa = round(3.1 + i * 0.08, 2)
            line(42, 58, "ACADEMIC TRANSCRIPT", 22, True)
            for j, (label, v) in enumerate(
                [
                    ("University", "Example College"),
                    ("Student Name", names[i]),
                    ("Student ID", sid),
                    ("Academic Year", "2025-2026"),
                    ("GPA", f"{gpa:.2f}"),
                ]
            ):
                line(42, 105 + 32 * j, label + ":", 13, True)
                line(215, 105 + 32 * j, v)
            rows = [
                ["CS101", "Computer Science", 3, 80 + i],
                ["MA102", "Calculus", 4, 91 - i],
                ["EN103", "English", 3, 75 + i],
            ]
            grid(
                [42, 169, 365, 460, 570],
                278,
                [
                    [
                        "Course Code",
                        "Course Name",
                        "Credits",
                        "Score" if i % 2 == 0 else "Final Score",
                    ],
                    *rows,
                ],
            )
            expected = dict(
                student_id=sid,
                student_name=names[i],
                gpa=gpa,
                subjects=[
                    dict(zip(("code", "name", "credits", "score"), r)) for r in rows
                ],
            )
        line(42, 730, "Synthetic sample for academic testing", 10)
        if i >= 5:
            pix = page.get_pixmap(matrix=pdf.Matrix(1.75, 1.75))
            doc.close()
            doc = pdf.open()
            doc.new_page(width=612, height=792).insert_image(
                pdf.Rect(0, 0, 612, 792), stream=pix.tobytes("jpeg", jpg_quality=90)
            )
        path = dest / (key + ".pdf")
        path.write_bytes(doc.tobytes(deflate=True))
        doc.close()
        with pdf.open(path) as saved:
            assert len(saved) == 1 and bool(saved[0].get_text()) == (i < 5)
        truth[key] = dict(
            kind=kind.upper(), format="text" if i < 5 else "scan", expected=expected
        )
(dest / "truth.json").write_text(json.dumps(truth, indent=2))
print(len(truth), "single-page samples")
