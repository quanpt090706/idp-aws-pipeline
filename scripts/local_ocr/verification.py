"""Reread ambiguous fields with page/row evidence and conservative decisions."""

import re
from copy import deepcopy
from decimal import ROUND_HALF_UP, Decimal
from subprocess import SubprocessError
from time import perf_counter

from PIL import Image

from lambdas.parse.parsers.common import normalize_label

from .extract import best_total, money_rows, transcript
from .layout import Page, map_box, tesseract, vietocr


def _padded(rect, padding=0.004):
    x0, y0, x1, y1 = rect
    return (
        max(0, x0 - padding),
        max(0, y0 - padding),
        min(1, x1 + padding),
        min(1, y1 + padding),
    )


def _join_rect(rects):
    return (
        min(r[0] for r in rects),
        min(r[1] for r in rects),
        max(r[2] for r in rects),
        max(r[3] for r in rects),
    )


def _inside(box, area):
    x, y = box.center
    return area[0] <= x <= area[2] and area[1] <= y <= area[3]


def _candidate_value(entry):
    return entry["values"][-1]["amount"] if entry else None


def _invoice_reason(extracted, money, warnings):
    selected = best_total(money)
    original = extracted.get("total_amount")
    totals = [m for m in money if m["kind"] in ("total", "final", "due", "balance")]
    if original is None:
        return "MISSING_TOTAL", "Chưa đọc được số tiền gắn với nhãn tổng.", selected
    payment = next(
        (
            m
            for m in money
            if m["kind"] in ("paid", "balance") and _candidate_value(m) == original
        ),
        None,
    )
    if payment and (
        not selected
        or selected["kind"] == "balance"
        or _candidate_value(selected) != original
    ):
        return (
            "BALANCE_OR_PAID",
            "Giá trị trùng dòng đã trả hoặc còn nợ.",
            selected or payment,
        )
    if len({v["amount"] for m in totals for v in m["values"]}) > 1:
        return (
            "COMPETING_TOTALS",
            "Có nhiều số cạnh các nhãn tổng tiền hoặc phải trả.",
            selected,
        )
    if selected and _candidate_value(selected) != original:
        return "MISALIGNED_TOTAL", "Số chuẩn hóa khác số trên dòng nhãn tổng.", selected
    computed = _computed_total(money, extracted.get("currency"))
    if computed is not None and _minor(original, extracted.get("currency")) != computed:
        return (
            "TOTAL_ARITHMETIC",
            "Tổng tiền lệch phép cộng các thành phần đã đọc được.",
            selected,
        )
    if any(
        w.get("field") == "total_amount"
        and w.get("code") in ("TOTAL_MISMATCH", "LOW_CONFIDENCE")
        for w in warnings
    ):
        return (
            "TOTAL_RECHECK",
            "Tổng tiền có cảnh báo độ tin cậy hoặc số liệu không khớp.",
            selected,
        )
    return None


def _minor(value, currency):
    precision = {
        "VND": 0,
        "JPY": 0,
        "KRW": 0,
        "KWD": 3,
        "BHD": 3,
        "OMR": 3,
        "JOD": 3,
    }.get(currency, 2)
    return Decimal(str(value)).quantize(
        Decimal(1).scaleb(-precision), rounding=ROUND_HALF_UP
    )


def _computed_total(money, currency):
    # Every printed adjustment used must have one unambiguous amount in the same currency.
    parts = {}
    for kind in ("subtotal", "tax", "discount", "fee"):
        matches = [row for row in money if row["kind"] == kind]
        if any(
            len(row["values"]) != 1
            or (
                currency
                and row["values"][0]["currency"]
                and row["values"][0]["currency"] != currency
            )
            for row in matches
        ):
            return None
        if kind != "fee" and len(matches) > 1:
            return None
        parts[kind] = [Decimal(str(row["values"][0]["amount"])) for row in matches]
    if not parts["subtotal"] or not any(
        parts[kind] for kind in ("tax", "discount", "fee")
    ):
        return None
    return _minor(
        sum(parts["subtotal"] + parts["tax"] + parts["fee"])
        - sum(map(abs, parts["discount"])),
        currency,
    )


def _reread(document, page, regions, language, source, clock, cache):
    start = perf_counter()
    results = []
    try:
        if source != "PDF_TEXT":
            original = document.text(page)
            pdf_boxes = [
                box for region in regions for box in original if _inside(box, region)
            ]
            if (
                pdf_boxes
                and len(pdf_boxes) >= 2
                and any(re.search(r"\d", b.text) for b in pdf_boxes)
            ):
                results.append(Page(page, "PDF_TEXT", language, pdf_boxes))
        engine = (
            "VIETOCR"
            if source == "TESSERACT"
            or (language == "vi" and source in ("PDF_TEXT", "TEXTRACT"))
            else "TESSERACT"
        )
        boxes = []
        for region in regions:
            key = (page, region, engine)
            if key not in cache:
                image = document.render(page, region, zoom=2)
                if min(image.size) < 3:
                    cache[key] = []
                else:
                    read = (
                        vietocr(image)
                        if engine == "VIETOCR"
                        else tesseract(image, crop=True, language=language)
                    )
                    cache[key] = [map_box(box, region) for box in read]
            boxes.extend(cache[key])
        results.append(Page(page, engine, language, boxes))
        return results, None
    except (OSError, RuntimeError, ValueError, ArithmeticError, SubprocessError) as exc:
        # A failed alternate engine leaves the primary result available for manual review.
        return results, type(exc).__name__
    finally:
        clock["reread_ms"] += (perf_counter() - start) * 1000


def _review(field, page, regions, reason, original, source, position=None):
    return {
        "field": field,
        "page": page,
        "regions": regions,
        "code": reason[0],
        "reason": reason[1],
        "before": original,
        "after": original,
        "reread": None,
        "source": source,
        "position": position,
        "outcome": "review_required",
    }


def _invoice(document, pages, result, money, apply, timing, cache):
    issue = _invoice_reason(result["extracted"], money, result["warnings"])
    if issue is None:
        return []
    code, message, anchor = issue
    if anchor is None:
        subtotal = next((r for r in money if r["kind"] == "subtotal"), None)
        hint = (
            next((p for p in pages if p.number == subtotal["page"]), None)
            if subtotal
            else None
        ) or next((p for p in reversed(pages) if p.boxes), pages[-1])
        page, source = hint.number, hint.engine
        # Search below the last known subtotal/tax rather than creating a total from an unlabeled number.
        nearby = [
            r for r in money if r["page"] == page and r["kind"] in ("subtotal", "tax")
        ]
        end = max((r["rect"][3] for r in nearby), default=0.50)
        regions = (
            [(0, max(0, end - 0.01), 1, min(1, end + 0.30))]
            if nearby
            else [(0, 0.50, 1, 1)]
        )
    else:
        page, source = anchor["page"], anchor["engine"]
        regions = [_padded(anchor["rect"], 0.008)]
    language = next((p.language for p in pages if p.number == page), "en")
    current = result["extracted"]["total_amount"]
    review = _review("total_amount", page, regions, (code, message), current, source)
    rereads, error = _reread(document, page, regions, language, source, timing, cache)
    review.update(attempted=True, reread_error=error, evidence=[])
    currency = result["extracted"].get("currency")
    computed = _computed_total(money, currency)
    for alternate in rereads:
        candidates = [
            r for r in money_rows([alternate]) if r["kind"] in ("final", "total", "due")
        ]
        review["evidence"].append(
            {"engine": alternate.engine, "candidates": candidates}
        )
        if alternate.engine == source:
            continue
        values = {
            v["amount"]
            for row in candidates
            for v in row["values"]
            if not currency or not v["currency"] or v["currency"] == currency
        }
        if len(values) != 1:
            continue
        reread = next(iter(values))
        review["reread"] = reread
        review["reread_source"] = alternate.engine
        clear = any(r["kind"] in ("final", "total") for r in candidates)
        exact = (
            bool(currency)
            and computed is not None
            and _minor(reread, currency) == computed
        )
        if (
            clear
            and exact
            and reread != current
            and code
            in (
                "TOTAL_ARITHMETIC",
                "TOTAL_RECHECK",
                "BALANCE_OR_PAID",
                "MISALIGNED_TOTAL",
                "COMPETING_TOTALS",
                "MISSING_TOTAL",
            )
        ):
            review["supported_candidate"] = reread
            if apply:
                result["extracted"]["total_amount"] = reread
                review.update(after=reread, outcome="corrected")
            break
    return [review]


def _grade_value(subject):
    return (
        subject.get("score")
        if subject.get("score") is not None
        else subject.get("letter_grade")
    )


def _row_reason(record):
    selected = record["selected"]
    options = record["options"]
    if selected is None or selected["value"] is None:
        return "GRADE_COLUMN", "Chưa xác định được điểm thuộc cột kết quả của môn."
    if (
        selected["scale"] is not None
        and isinstance(selected["value"], (int, float))
        and selected["value"] > selected["scale"]
    ):
        return "GRADE_SCALE", "Điểm vượt thang ghi ở tiêu đề cột."
    area, adjacent = selected["rect"], record.get("adjacent_row")
    if area and adjacent and adjacent[1] <= (area[1] + area[3]) / 2 <= adjacent[3]:
        return (
            "GRADE_ALIGNMENT",
            "Ô điểm lấn vào hàng liền trước. Cần xác nhận môn tương ứng.",
        )
    if (
        len(
            {
                o["value"]
                for o in options
                if o["value"] is not None and o["column"] == selected["column"]
            }
        )
        > 1
    ):
        return (
            "GRADE_COMPETING",
            "Một hàng có nhiều điểm. Cần đối chiếu tiêu đề và vị trí ô.",
        )
    if selected["confidence"] is not None and selected["confidence"] < 75:
        return "GRADE_LOW_CONFIDENCE", "Chữ trong ô điểm có độ tin cậy thấp."
    return None


def _identity(subject, other):
    if subject["code"] and other["code"]:
        return normalize_label(subject["code"]) == normalize_label(other["code"])
    return bool(
        subject["name"]
        and normalize_label(subject["name"]) == normalize_label(other["name"] or "")
    )


def _grades(document, pages, result, positions, unresolved, apply, timing, cache):
    reviews = []
    for offset, record in enumerate(positions):
        index = record.get("subject_index", offset)
        subject = result["extracted"]["subjects"][index]
        reason = _row_reason(record)
        if reason is None:
            continue
        header = record["header_rect"]
        row = record["rect"]
        # Use the same x range for the header and row to retain column alignment.
        area = (header[0], row[1], header[2], row[3])
        regions = [_padded(header, 0.0015), _padded(area, 0.002)]
        page, source = record["page"], record["engine"]
        language = next((p.language for p in pages if p.number == page), "en")
        value = _grade_value(subject)
        review = _review(
            f"subjects[{index}].grade", page, regions, reason, value, source, index
        )
        review["subject"] = subject.get("name") or subject.get("code")
        rereads, error = _reread(
            document, page, regions, language, source, timing, cache
        )
        review.update(attempted=True, reread_error=error, evidence=[])
        for reread in rereads:
            if reread.engine == source:
                continue
            alternative, anchors, _ = transcript([reread])
            matched = [
                (alternative["extracted"]["subjects"][anchor["subject_index"]], anchor)
                for anchor in anchors
                if _identity(subject, alternative["extracted"]["subjects"][anchor["subject_index"]])
            ]
            if len(matched) != 1:
                continue
            found, proof = matched[0]
            alt_grade = _grade_value(found)
            if alt_grade is None:
                continue
            review["evidence"].append(
                {"engine": reread.engine, "options": proof["options"]}
            )
            review.update(reread=alt_grade, reread_source=reread.engine)
            choice = proof["selected"]
            original = record["selected"]
            wrong_column = (
                original
                and choice
                and original["column"] != "final"
                and any(
                    o["column"] == "final" and abs(o["x"] - choice["x"]) < 0.03
                    for o in record["options"]
                )
            )
            out_of_scale = (
                reason[0] == "GRADE_SCALE"
                and choice
                and isinstance(alt_grade, (int, float))
                and (alt_grade <= original["scale"])
            )
            if (
                choice
                and choice["column"] == "final"
                and alt_grade != value
                and (wrong_column or out_of_scale)
            ):
                review["supported_candidate"] = alt_grade
                if apply:
                    subject.update(
                        score=found["score"], letter_grade=found["letter_grade"]
                    )
                    review.update(after=alt_grade, outcome="corrected")
                break
        reviews.append(review)
    for item in unresolved:
        page, source = item["page"], item["engine"]
        # One page-level review when even the table header/subject identity cannot be established.
        if any(r["page"] == page for r in reviews):
            continue
        language = next((p.language for p in pages if p.number == page), "en")
        region = _padded(item["rect"])
        review = _review(
            "subjects",
            page,
            [region],
            ("GRADE_TABLE", "Chưa ghép được hàng môn với tiêu đề cột điểm."),
            None,
            source,
        )
        rereads, error = _reread(
            document, page, [region], language, source, timing, cache
        )
        review.update(
            attempted=True,
            reread_error=error,
            evidence=[
                {
                    "engine": p.engine,
                    "recognized_rows": len(transcript([p])[0]["extracted"]["subjects"]),
                }
                for p in rereads
            ],
        )
        reviews.append(review)
    return reviews


def verify(document, pages, result, kind, layout, *, apply=False):
    start = perf_counter()
    before = deepcopy(result["extracted"])
    timing = {"reread_ms": 0.0}
    cache = {}
    if kind == "INVOICE":
        records = _invoice(document, pages, result, layout, apply, timing, cache)
    else:
        records = _grades(document, pages, result, *layout, apply, timing, cache)
    for record in records:
        if record["outcome"] == "corrected":
            continue
        result["warnings"].append(
            {
                "code": record["code"],
                "field": record["field"],
                "message": record["reason"],
            }
        )
    timing["verification_ms"] = (perf_counter() - start) * 1000
    return {
        "before": before,
        "after": deepcopy(result["extracted"]),
        "records": records,
        "attempt_count": len(cache),
        "timings": timing,
    }


def preview(document, record):
    images = [document.render(record["page"], region) for region in record["regions"]]
    canvas = Image.new(
        "RGB",
        (
            max(image.width for image in images),
            sum(i.height for i in images) + 8 * (len(images) - 1),
        ),
        "white",
    )
    y = 0
    for image in images:
        canvas.paste(image, (0, y))
        y += image.height + 8
    return canvas
