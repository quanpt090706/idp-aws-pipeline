"""Generate Vietnamese invoices, raster OCR inputs, and paired ground truth."""

import argparse
import json
import random
from datetime import date, timedelta
from pathlib import Path

import pymupdf
from PIL import Image, ImageEnhance, ImageFilter, ImageOps


DEFAULT_OUTPUT = Path("tests/samples/ocr/benchmark_vi")
FONT_FILES = (
    "dejavu/DejaVuSans.ttf", "liberation/LiberationSerif-Regular.ttf",
    "liberation/LiberationSans-Regular.ttf",
)
LAYOUTS = {
    "vat": (595, 842, "HÓA ĐƠN GIÁ TRỊ GIA TĂNG", "Tổng cộng thanh toán"),
    "retail": (595, 720, "HÓA ĐƠN BÁN LẺ", "Tổng tiền"),
    "service": (595, 750, "HÓA ĐƠN DỊCH VỤ", "Số tiền phải trả"),
    "receipt": (330, 685, "PHIẾU THANH TOÁN", "Thành tiền thanh toán"),
}
QUALITIES = ("clean", "scan", "degraded")
VENDORS = ("Ánh Dương", "Bến Nghé", "Đồi Thông", "Hải Âu", "Mây Trắng", "Thảo Nguyên", "Vĩnh Phúc")
PRODUCTS = (
    "Cà phê rang xay", "Chè sen", "Gạo thơm", "Sữa tươi", "Nước ép ổi",
    "Bánh đậu xanh", "Bắp sấy", "Mật ong rừng", "Bút bi xanh", "Giấy in A4",
)
SERVICES = ("Bảo trì máy in", "Vận chuyển nội thành", "Lắp đặt thiết bị", "Vệ sinh định kỳ", "Phí đóng gói")
CITIES = ("Hà Nội", "Đà Nẵng", "Huế", "Cần Thơ", "Đà Lạt")


def make_invoice(rng, layout, serial):
    invoice_date = date(2024, 1, 1) + timedelta(days=rng.randrange(730))
    products = SERVICES if layout == "service" else PRODUCTS
    items = []
    for description in rng.sample(products, rng.randint(2, min(6, len(products)))):
        quantity = rng.randint(1, 8)
        unit_price = rng.randint(20, 390) * 1000
        items.append({
            "description": description,
            "quantity": quantity,
            "unit_price": unit_price,
            "amount": quantity * unit_price,
        })
    subtotal = sum(item["amount"] for item in items)
    tax_rate = rng.choice((8, 10)) if layout in {"vat", "service"} else 0
    tax = subtotal * tax_rate // 100
    vendor_prefixes = ("Công ty", "Doanh nghiệp", "Trung tâm") if tax_rate else (
        "Cửa hàng", "Đại lý", "Hộ kinh doanh",
    )
    vendor_prefix = vendor_prefixes[(serial - 1) % len(vendor_prefixes)]
    fields = {
        "vendor_name": f"{vendor_prefix} {rng.choice(VENDORS)}",
        "invoice_number": f"DEMO-{serial:04d}",
        "invoice_date": invoice_date.isoformat(),
        "subtotal": subtotal,
        "tax_amount": tax,
        "total_amount": subtotal + tax,
        "currency": "VND",
    }
    separator = rng.choice((".", ",", " "))

    def money(amount):
        return f"{amount:,}".replace(",", separator)

    printed_date = rng.choice((
        invoice_date.strftime("%d/%m/%Y"), invoice_date.strftime("%d-%m-%Y"),
        invoice_date.isoformat(),
        f"Ngày {invoice_date.day:02} tháng {invoice_date.month:02} năm {invoice_date.year}",
    ))
    printed = {
        **fields,
        "invoice_date": printed_date,
        "subtotal": money(subtotal),
        "tax_amount": money(tax),
        "total_amount": money(subtotal + tax),
        "currency": rng.choice(("VND", "VNĐ", "đồng", "₫")),
    }
    return fields, printed, items, tax_rate, money


def render_invoice(path, layout, font_path, printed, items, tax_rate, money, city):
    width, height, title, total_label = LAYOUTS[layout]
    margin = 24 if layout == "receipt" else 43
    compact = layout == "receipt"
    accent = {"vat": (0.03, 0.20, 0.40), "service": (0.04, 0.32, 0.24),
              "retail": (0.55, 0.09, 0.13), "receipt": (0.18, 0.18, 0.18)}[layout]
    black = (0.1, 0.1, 0.1)
    font = pymupdf.Font(fontfile=str(font_path))
    lines = []
    with pymupdf.open() as document:
        page = document.new_page(width=width, height=height)
        page.insert_font(fontname="InvoiceFont", fontfile=str(font_path))

        def write(x, y, value, size=11, color=black, align="left"):
            value = str(value)
            missing = {char for char in value if not font.has_glyph(ord(char), fallback=False)}
            if missing:
                raise ValueError(f"{font_path.name} has no glyph for {sorted(missing)!r}")
            length = font.text_length(value, fontsize=size)
            if align == "center":
                x -= length / 2
            elif align == "right":
                x -= length
            if x < 0 or x + length > width:
                raise ValueError(f"Text overflows {layout} page: {value!r}")
            page.insert_text((x, y), value, fontname="InvoiceFont", fontsize=size, color=color)
            lines.append((y, x, value))

        def rule(y):
            page.draw_line((margin, y), (width - margin, y), color=accent, width=0.6)

        if layout == "vat":
            page.draw_rect((margin - 12, 28, width - margin + 12, height - 26), color=accent)
            write(width / 2, 63, title, 21, accent, "center")
            write(margin, 103, printed["vendor_name"], 15)
            write(width - margin, 103, printed["invoice_number"], 11, black, "right")
        elif layout == "service":
            page.draw_rect((0, 0, width, 92), fill=accent, color=accent)
            write(margin, 54, title, 21, (1, 1, 1))
            write(margin, 122, printed["vendor_name"], 17)
            write(width - margin, 122, printed["invoice_number"], 11, black, "right")
        elif layout == "retail":
            write(margin, 60, printed["vendor_name"], 15)
            write(width - margin, 60, title, 20, accent, "right")
            write(width - margin, 102, printed["invoice_number"], 11, black, "right")
        else:
            write(width / 2, 54, printed["vendor_name"], 14, black, "center")
            write(width / 2, 83, title, 17, accent, "center")
            write(width / 2, 109, printed["invoice_number"], 10, black, "center")

        write(margin, 150, f"Địa chỉ mẫu: {city}")
        date_text = printed["invoice_date"]
        write(margin, 174, date_text if date_text.startswith("Ngày") else f"Ngày lập: {date_text}")
        write(margin, 199, "Khách hàng: Khách lẻ")
        rule(220)

        quantity_x = width - (120 if compact else 220)
        price_x = width - margin - 98
        right = width - margin
        headings = [(margin + 3, "Mặt hàng", "left"), (quantity_x, "SL", "right")]
        if not compact:
            headings.append((price_x, "Đơn giá", "right"))
        headings.append((right - 3, "Thành tiền", "right"))
        for x, text, align in headings:
            write(x, 243, text, 10 if compact else 12, accent, align)
        rule(253)

        y = 277
        for index, item in enumerate(items):
            if layout in {"vat", "service"} and index % 2 == 0:
                page.draw_rect((margin, y - 15, right, y + 7), fill=(0.94, 0.96, 0.97), color=None)
            write(margin + 3, y, item["description"], 10 if compact else 12)
            write(quantity_x, y, item["quantity"], 10 if compact else 12, black, "right")
            if not compact:
                write(price_x, y, money(item["unit_price"]), 12, black, "right")
            write(right - 3, y, money(item["amount"]), 10 if compact else 12, black, "right")
            y += 26
        rule(y - 7)

        if tax_rate:
            write(margin, y + 20, "Cộng tiền hàng")
            write(right, y + 20, printed["subtotal"], 12, black, "right")
            write(margin, y + 43, f"Thuế GTGT {tax_rate}%")
            write(right, y + 43, printed["tax_amount"], 12, black, "right")
        write(margin, y + 74, total_label, 10 if compact else 14, accent)
        write(right, y + 74, f"{printed['total_amount']} {printed['currency']}", 12 if compact else 16, accent, "right")
        write(margin, y + 114, "TÀI LIỆU GIẢ LẬP DÙNG ĐỂ KIỂM THỬ", 9, black)
        document.save(path, garbage=4, deflate=True, no_new_id=True)
        pixmap = page.get_pixmap(dpi=150, alpha=False)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
    return image, [text for _, _, text in sorted(lines)]


def raster_variant(image, quality, rng):
    if quality == "clean":
        return image, {"dpi_before_resize": 150, "format": "png"}
    if quality == "scan":
        angle, blur, scale, contrast, jpeg = rng.choice((-2.0, 2.0)), 0.45, 0.85, 0.89, 68
    else:
        angle, blur, scale, contrast, jpeg = rng.choice((-4.0, 4.0)), 0.9, 0.68, 0.65, 35
    image = ImageOps.grayscale(image)
    image = image.resize((round(image.width * scale), round(image.height * scale)), Image.Resampling.LANCZOS)
    image = ImageEnhance.Contrast(image).enhance(contrast)
    image = image.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True, fillcolor=238)
    image = image.filter(ImageFilter.GaussianBlur(blur))
    return image, {
        "dpi_before_resize": 150, "format": "jpeg", "angle_degrees": angle,
        "scale": scale, "gaussian_blur_px": blur, "contrast": contrast, "jpeg_quality": jpeg,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    parser.add_argument("--font-dir", type=Path, default=Path("/usr/share/fonts/truetype"))
    parser.add_argument("--seed", type=int, default=20261216)
    parser.add_argument("--per-group", type=int, default=4)
    args = parser.parse_args()
    if args.per_group < 1:
        parser.error("--per-group must be positive")
    fonts = [args.font_dir / name for name in FONT_FILES]
    for path in fonts:
        if not path.is_file():
            parser.error(f"missing font: {path}")

    rng = random.Random(args.seed)
    for directory in ("pdf", "images"):
        (args.output / directory).mkdir(parents=True, exist_ok=True)

    samples = []
    for layout in LAYOUTS:
        for quality in QUALITIES:
            for _ in range(args.per_group):
                serial = len(samples) + 1
                sample_id = f"{layout}-{quality}-{serial:03d}"
                fields, printed, items, tax_rate, money = make_invoice(rng, layout, serial)
                font = fonts[(serial - 1) % len(fonts)]
                pdf_path = f"pdf/{sample_id}.pdf"
                raster, lines = render_invoice(
                    args.output / pdf_path, layout, font, printed, items,
                    tax_rate, money, rng.choice(CITIES),
                )
                raster, transform = raster_variant(raster, quality, rng)
                ext = "jpg" if transform["format"] == "jpeg" else "png"
                image_path = f"images/{sample_id}.{ext}"
                options = {"quality": transform["jpeg_quality"]} if ext == "jpg" else {}
                raster.save(args.output / image_path, **options)
                printable_fields = {"vendor_name", "invoice_date", "invoice_number", "total_amount", "currency"}
                if tax_rate:
                    printable_fields.update(("subtotal", "tax_amount"))
                samples.append({
                    "id": sample_id, "layout": layout, "quality": quality,
                    "pdf": pdf_path, "image": image_path, "font": font.name, "transform": transform,
                    "fields": fields, "printed_fields": {key: printed[key] for key in sorted(printable_fields)},
                    "items": items, "tax_rate_percent": tax_rate, "reference_lines": lines,
                })

    manifest = {"version": 1, "seed": args.seed, "per_group": args.per_group, "samples": samples}
    (args.output / "ground_truth.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(f"Generated {len(samples)} synthetic invoices in {args.output}")


if __name__ == "__main__":
    main()
