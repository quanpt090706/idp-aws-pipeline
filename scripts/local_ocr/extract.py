"""Derive normalized fields and positional evidence from local OCR."""

import re
from dataclasses import dataclass, replace
from decimal import Decimal, InvalidOperation
from subprocess import TimeoutExpired

from PIL import Image, ImageOps

from lambdas.parse.parsers.common import detect_currency, normalize_label
from lambdas.parse.parsers.invoice import parse_invoice
from lambdas.parse.parsers.transcript import (
    _transcript_number,
    parse_transcript,
)
from lambdas.vi_ocr import handler as vi

from .layout import bounds, line_text, phrases, tesseract, visual_rows

CURRENCY = r"VND|VNĐ|USD|EUR|GBP|MYR|RM|\$|£|€|₫"
AMOUNTS = re.compile(
    rf"(?<![\w.,])(?:({CURRENCY})\s*)?(-?\d+(?:(?:[.,’]\d+)|(?: \d{{3}}\b))*)"
    rf"(?:\s*({CURRENCY}))?(?![\w.,%])",
    re.I,
)
MONEY_LABELS = (
    (
        "balance",
        r"total amount due including|balance due|outstanding (?:amount|balance)|remains to pay|"
        r"remaining balance|con no|con lai|so du|tien con phai tra",
    ),
    (
        "paid",
        r"already paid|paid amount|cash(?: tendered)?|payment received|change(?: due)?|"
        r"tender(?:ed)?|da thanh toan|da tra|tien khach dua|tien thua",
    ),
    (
        "subtotal",
        r"sub[ -]?total|total (?:sales )?(?:excl(?:uding)?|before) (?:gst|tax|vat)|"
        r"cong tien hang|tong tien hang|tam tinh|tong tien truoc thue",
    ),
    (
        "tax",
        r"total includes \d+(?:[.,]\d+)?\s*%? gst|"
        r"(?:(?:total|sales) )?(?:tax|vat|gst)(?! (?:id|reg|no|summary|number|invoice))(?: amount| total)?|"
        r"(?:tien )?thue(?: gtgt)?",
    ),
    ("discount", r"discount|giam gia|chiet khau"),
    (
        "fee",
        r"service (?:charge|chg|fee)|shipping|handling|surcharge|round(?:ing)?(?: adjustment)?|"
        r"phu phi|phi van chuyen|lam tron",
    ),
    (
        "final",
        r"(?:grand|net|invoice|takeout) total|total invoice|total rounded|total (?:sales )?(?:incl(?:usive of)?|after) "
        r"(?:gst|tax|vat)|total (?:amt|amount) (?:payable|incl(?:usive of)?(?: gst| tax| vat)?)|"
        r"tong (?:cong )?(?:tien )?thanh toan|tong tien sau thue|tong cong",
    ),
    (
        "due",
        r"total (?:amount )?due|amount (?:due|payable)|to pay|so tien phai (?:tra|thanh toan)",
    ),
    (
        "total",
        r"total(?! (?:items?|qty|quantity|hours|credits|weight|units?|includes?|tax|sales excl))"
        r"(?: service amount| amount)?|tong tien",
    ),
)
MONEY_PATTERNS = [
    (kind, re.compile(rf"^(?:{pattern})(?=\b|$)")) for kind, pattern in MONEY_LABELS
]
TOTAL_RANK = {"final": 4, "total": 3, "due": 2, "balance": 1}


def amount(value):
    token = value.replace(" ", "").replace("’", "")
    if re.fullmatch(r"-?\d+(?:[.,]\d{3})+", token):
        token = re.sub(r"[.,]", "", token)
    elif "," in token and "." in token:
        decimal = "," if token.rfind(",") > token.rfind(".") else "."
        token = token.replace("." if decimal == "," else ",", "").replace(decimal, ".")
    else:
        token = token.replace(",", ".")
    try:
        return Decimal(token)
    except InvalidOperation:
        return None


def money_rows(pages):
    entries = []
    for page in pages:
        for row in visual_rows(page.boxes):
            text = line_text(row)
            named = normalize_label(text)
            for kind, pattern in MONEY_PATTERNS:
                match = pattern.match(named)
                if not match:
                    continue
                # Amounts must follow the label. A percent and a table quantity are not amounts.
                prefix = r"^\W*" + r"[^\w]*".join(map(re.escape, match.group().split()))
                original_label = re.match(prefix, _fold(text))
                tail = text[original_label.end() :] if original_label else ""
                matches = list(AMOUNTS.finditer(tail))
                if kind in ("tax", "fee") and re.search(r"\d\s*%", tail):
                    matches = [
                        m
                        for m in matches
                        if not tail[m.end() :].lstrip().startswith("%")
                    ]
                values = []
                for m in matches:
                    v = amount(m[2])
                    if v is None:
                        continue
                    mark = m[1] or m[3]
                    currency = (
                        "MYR"
                        if mark and mark.upper() in ("MYR", "RM")
                        else detect_currency(mark)
                    )
                    values.append({"amount": float(v), "currency": currency})
                if values:
                    # A sales subtotal row can include columns for tax and gross. Keep all values for review.
                    entries.append(
                        {
                            "page": page.number,
                            "engine": page.engine,
                            "kind": kind,
                            "text": text,
                            "rect": bounds(row),
                            "values": values,
                            "confidence": min(
                                (b.confidence for b in row if b.confidence is not None),
                                default=None,
                            ),
                        }
                    )
                break
    return entries


def _fold(text):
    from lambdas.parse.parsers.invoice_vi import _fold as fold

    return fold(text)


def best_total(money):
    candidates = [r for r in money if r["kind"] in TOTAL_RANK]
    return max(
        candidates,
        key=lambda r: (
            TOTAL_RANK[r["kind"]],
            len(r["values"]) == 1,
            r["confidence"] or 0,
        ),
        default=None,
    )


def _summary(kind, text, confidence):
    return {
        "Type": {"Text": kind},
        "ValueDetection": {"Text": text, "Confidence": confidence},
    }


def invoice(pages, signals, language, order):
    money = money_rows(pages)
    selected = best_total(money)
    if pages and any(p.language == "vi" for p in pages):
        raw = {
            "pages": [
                [
                    {
                        "text": b.text,
                        "polygon": _polygon(b.rect),
                        "confidence": b.confidence / 100
                        if b.confidence is not None
                        else None,
                    }
                    for row in visual_rows(p.boxes)
                    for b in phrases(row)
                ]
                for p in pages
            ],
            "engine": "PDF_TEXT"
            if all(p.engine == "PDF_TEXT" for p in pages)
            else "VIETOCR",
        }
        result = vi.normalize_invoice(raw, signals, language, order)
        return result, money
    lines = [
        (
            line_text(row),
            min((b.confidence for b in row if b.confidence is not None), default=80),
        )
        for p in pages
        for row in visual_rows(p.boxes)
    ]
    fields = []
    keys = {
        "INVOICE_RECEIPT_ID": r"(?:invoice|receipt|bill|tax invoice)\s*(?:no\.?|number|#|id)\s*[:#]?\s*([\w/-]*\d[\w/-]*)",
        "INVOICE_RECEIPT_DATE": r"(?:invoice date|receipt date|issue date|date)\s*[:#]?\s*(\d[\w./ -]*?\d)(?:\s|$)",
        "VENDOR_NAME": r"(?:vendor|seller|merchant|supplier|from)\s*:\s*(.+)",
    }
    for key, pattern in keys.items():
        for line, score in lines:
            match = re.search(rf"(?:^|\s){pattern}(?=\s|$)", line, re.I)
            if match:
                fields.append(_summary(key, match[1].strip(), score))
                break
    for key, entry in (
        ("TOTAL", selected),
        (
            "SUBTOTAL",
            next(
                (r for r in money if r["kind"] == "subtotal" and len(r["values"]) == 1),
                None,
            ),
        ),
        (
            "TAX",
            next(
                (r for r in money if r["kind"] == "tax" and len(r["values"]) == 1), None
            ),
        ),
    ):
        if entry:
            value = entry["values"][-1]
            if key == "TOTAL" and entry["kind"] in ("balance", "due"):
                key = "AMOUNT_DUE"
            entry_field = _summary(key, str(value["amount"]), entry["confidence"] or 80)
            if value["currency"]:
                entry_field["Currency"] = {"Code": value["currency"]}
            fields.append(entry_field)
    result = parse_invoice(
        {"ExpenseDocuments": [{"SummaryFields": fields}]},
        requested_date_order=order,
        date_evidence=signals.date_orders,
    )
    result["warnings"].extend(signals.warnings(language, "INVOICE"))
    return result, money


def _polygon(rect):
    x, y, x1, y1 = rect
    return ((x, y), (x1, y), (x1, y1), (x, y1))


HEADER = {
    "code": (
        "course code",
        "subject code",
        "unit code",
        "subj no",
        "crs id",
        "ma mon",
        "ma hoc phan",
        "code",
    ),
    "name": (
        "course name",
        "course title",
        "subject name",
        "ten mon",
        "ten hoc phan",
        "mon hoc",
        "course",
        "courses",
        "subject",
        "unit title",
        "name",
        "description",
    ),
    "credits": (
        "credits awarded",
        "credit earned",
        "earned",
        "credit hours",
        "credits",
        "credit",
        "ect s",
        "ects",
        "cr",
        "tin chi",
        "so tc",
        "cred",
    ),
    "final": (
        "final grade",
        "final score",
        "final mark",
        "overall score",
        "diem tong ket",
        "diem cuoi ky",
        "diem cuoi cung",
        "diem tong",
        "ket qua",
        "l1",
    ),
    "grade": ("grade", "grd", "score", "mark", "mark percent", "diem", "numeric grade"),
    "letter": ("letter grade", "diem chu", "xep loai"),
    "component": (
        "midterm",
        "mid term",
        "midterm score",
        "diem giua ky",
        "diem qua trinh",
        "coursework",
        "exam",
        "quiz",
        "grade points",
        "gp",
        "pts",
    ),
    "term": ("term", "semester", "hoc ky"),
    "other": (
        "date",
        "attempt",
        "remarks",
        "outcome",
        "institution",
        "status",
        "class hours",
        "type",
        "year",
        "weight",
        "unit",
    ),
}
HEADER_LOOKUP = {label: field for field, labels in HEADER.items() for label in labels}
GRADE_FIELDS = {"final", "grade", "letter", "component"}
LETTER = re.compile(
    r"(?:[A-F][+\-−]?|P|Pass|Fail|S|U|SAT|UNSAT|WD|W|IP|I|NG|CR|NC|HD|DI|PA|NN|NH|PX)", re.I
)
SUMMARY = re.compile(
    r"^(?:total|subtotal|cumulative|summary|grad(?:e|ing) scale|(?:term )?gpa\b|tong|diem trung binh|"
    r"stage average|academic (?:year|record)|credits earned|year (?:\d|summary)|course module|"
    r"ehrs\b|qpts\b|any attempt to alter|"
    r"\d{2,4} (?:grade|gpa)|(?:fall|spring|winter|summer) (?:\d{4}|semester|term|quarter)\b)"
)
COURSE_CODE = re.compile(r"(?:[A-Z]{1,12}[ -]?\d{1,9}[A-Z]?|[A-Z]{3,10}|\d{2,8})", re.I)


@dataclass
class Column:
    field: str
    text: str
    x: float
    rect: tuple[float, float, float, float]


def columns(row):
    output = []
    i = 0
    while i < len(row):
        for size in range(min(4, len(row) - i), 0, -1):
            span = row[i : i + size]
            label = line_text(span)
            named = normalize_label(label)
            r = bounds(span)
            field = HEADER_LOOKUP.get(named)
            if not field and _grade_limit(label) is not None:
                base = re.split(r"[(/%]|\b0\s*[-–]", label, maxsplit=1)[0]
                field = HEADER_LOOKUP.get(normalize_label(base))
            if re.fullmatch(r"\w{2,6} grade courses", named):
                field = "name"
            if field is None:
                continue
            if any(
                b.rect[0] - a.rect[2] > max(0.01, 2 * (r[3] - r[1]))
                for a, b in zip(span, span[1:])
            ):
                continue
            output.append(Column(field, label, (r[0] + r[2]) / 2, r))
            i += size
            break
        else:
            i += 1
    return output


def _partition(headers):
    groups = []
    for header in headers:
        if not groups or (
            header.field in ("name", "code", "term")
            and any(c.field in GRADE_FIELDS for c in groups[-1])
            and any(c.field == header.field for c in groups[-1])
        ):
            groups.append([])
        groups[-1].append(header)
    return [
        group
        for group in groups
        if any(
            left.field in ("name", "code") and right.field in ("final", "grade", "letter")
            for index, left in enumerate(group)
            for right in group[index + 1:]
        )
    ]


def _stacked_columns(previous, row, current):
    """Join adjacent header lines without joining an ordinary grade row."""
    if not previous or not current or row[0].center[1] - previous[0].center[1] > 0.03:
        return current
    prior = columns(previous)
    if not prior or not (
        any(c.field in GRADE_FIELDS for c in prior + current)
        and any(c.field in ("code", "name") for c in prior + current)
    ):
        return current
    merged = prior.copy()
    for c in current:
        close = next((i for i, p in enumerate(merged) if abs(p.x - c.x) < 0.027), None)
        if close is None:
            merged.append(c)
        else:
            old = merged[close]
            field = c.field if old.field == "other" or c.field == "final" else old.field
            merged[close] = replace(c, field=field, text=f"{old.text} {c.text}")
    for index, c in enumerate(merged):
        if c.field == "grade" and any(
            normalize_label(b.text) == "final" and abs(b.center[0] - c.x) < 0.026
            for b in previous
        ):
            merged[index] = replace(c, field="final", text=f"Final {c.text}")
    return sorted(merged, key=lambda c: c.x)


def _assigned(row, headers):
    cells = [[] for _ in headers]
    edges = [(a.x + b.x) / 2 for a, b in zip(headers, headers[1:])]
    name_index = next((i for i, c in enumerate(headers) if c.field == "name"), None)
    name_start = headers[name_index].rect[0] if name_index is not None else None
    next_start = (
        headers[name_index + 1].rect[0]
        if name_index is not None and name_index + 1 < len(headers)
        else 1
    )
    for box in row:
        index = sum(box.center[0] > edge for edge in edges)
        if name_index is not None and name_index > 0 and headers[name_index - 1].field == "code":
            joined = re.fullmatch(r"([A-Z]{2,8}\d{2,6})[_—–-]*([A-Z][a-z].*)", box.text)
            if joined and box.rect[0] < name_start:
                cells[name_index - 1].append(replace(box, text=joined[1]))
                cells[name_index].append(replace(box, text=joined[2]))
                continue
        if (
            name_start is not None
            and name_start - 0.015 <= box.center[0] < next_start - 0.02
            and (headers[index].field not in GRADE_FIELDS or box.rect[2] < next_start)
        ):
            index = name_index
        cells[index].append(box)
    return cells


@dataclass
class TableRegion:
    headers: list[Column]
    rect: tuple[float, float, float, float]
    bottom: float = 1.0


def _table_regions(rows):
    """Find table regions before regrouping the body words in each region."""
    regions, active, previous = [], [], []
    for row in rows:
        current = columns(row)
        groups = _partition(current)
        if not groups and not _partition(columns(previous)):
            groups = _partition(_stacked_columns(previous, row, current))
        previous = row
        if not groups:
            continue
        for group in groups:
            identity = next(i for i, c in enumerate(group) if c.field in ("name", "code"))
            if identity and group[identity].rect[0] - group[identity - 1].rect[2] > 0.12:
                group = group[identity:]
            left = max(0, group[0].rect[0] - 0.035)
            right = min(1, group[-1].rect[2] + 0.025)
            region_top = min(c.rect[1] for c in group)
            region = TableRegion(group, (left, region_top, right, max(c.rect[3] for c in group)))
            continuing = []
            for prior in active:
                a, b = prior.headers[0], prior.headers[-1]
                if a.rect[0] < group[-1].rect[2] and group[0].rect[0] < b.rect[2]:
                    prior.bottom = min(prior.bottom, region_top)
                    continue
                p0, p1, p2, p3 = prior.rect
                r0, r1, r2, r3 = region.rect
                if b.x < group[0].x:
                    edge = (b.rect[2] + group[0].rect[0]) / 2
                    prior.rect = (p0, p1, min(p2, edge), p3)
                    region.rect = (max(r0, edge), r1, r2, r3)
                else:
                    edge = (group[-1].rect[2] + a.rect[0]) / 2
                    prior.rect = (max(p0, edge), p1, p2, p3)
                    region.rect = (r0, r1, min(r2, edge), r3)
                continuing.append(prior)
            active = [*continuing, region]
            regions.append(region)
    return regions


def grade(text):
    text = re.sub(r"(?<=\d)\s+of\s+(?=\d)", "/", text.strip(), flags=re.I)
    value = _transcript_number(text, allow_scale=True)
    if value is not None:
        return value
    if LETTER.fullmatch(text):
        return text.upper().replace("−", "-")
    return None


def _grade_limit(label):
    match = re.search(
        r"\b(?:0\s*[-–/]\s*(4|5|10|20|100)|\((4|5|10|20|100)\)|(%))", label
    )
    if match:
        return int(match[1] or match[2] or 100)
    return None


def _extract_table_row(headers, row, page, header_box, last_row):
    inputs = _assigned(row, headers)
    texts = [line_text(cell) for cell in inputs]
    where = {
        c.field: i
        for i, c in enumerate(headers)
        if c.field in {"code", "name", "credits"}
    }
    code = texts[where["code"]].rstrip(" _—–-") if "code" in where else None
    name = texts[where["name"]].lstrip(" ~—–_=+-‘") if "name" in where else None
    code = code if code and COURSE_CODE.fullmatch(code) else None
    if not code and name and re.fullmatch(r"[A-Z]{1,12}[ -]?\d{1,9}[A-Z]?", name):
        code, name = name, None
    identity = f"{code or ''} {name or ''}".strip()
    if (
        not identity
        or SUMMARY.match(normalize_label(identity))
        or (name and not any(x.isalpha() for x in name))
    ):
        return None
    score_options = []
    for i, c in enumerate(headers):
        if c.field not in GRADE_FIELDS:
            continue
        v = grade(texts[i])
        score_options.append(
            {
                "column": c.field,
                "label": c.text,
                "text": texts[i],
                "value": v,
                "scale": _grade_limit(c.text),
                "x": c.x,
                "rect": bounds(inputs[i]) if inputs[i] else None,
                "confidence": min(
                    (b.confidence for b in inputs[i] if b.confidence is not None),
                    default=None,
                ),
            }
        )
    primary = [o for o in score_options if o["column"] == "final"] or [
        o for o in score_options if o["column"] in ("grade", "letter")
    ]
    numeric = [o for o in primary if normalize_label(o["label"]) in ("mark", "score")]
    categorical = [
        o for o in primary if normalize_label(o["label"]) in ("grade", "grd")
    ]
    if len(numeric) == len(categorical) == 1:
        categorical[0]["column"] = "letter"
    numeric_or_generic = [o for o in primary if o["column"] != "letter"]
    established = numeric_or_generic or primary
    selected = established[0] if len(established) == 1 else None
    value = selected["value"] if selected else None
    letter = next(
        (
            o["value"]
            for o in score_options
            if o["column"] == "letter" and isinstance(o["value"], str)
        ),
        None,
    )
    unit = next((i for i, c in enumerate(headers) if normalize_label(c.text) == "unit"), None)
    credit_text = texts[where.get("credits", unit)] if "credits" in where or unit is not None else ""
    if code and re.fullmatch(r"[A-Z]{2,3}\s+\d+(?:[.,]\d+)?", credit_text):
        credit_text = credit_text.split()[-1]
    credits = _transcript_number(
        "0" + credit_text if credit_text.startswith((".", ",")) else credit_text
    )
    if not code and credits is None and not any(o["value"] is not None for o in primary):
        return None
    subject = dict(
        code=code,
        name=name or None,
        credits=credits,
        score=value if isinstance(value, (int, float)) else None,
        letter_grade=letter or (value if isinstance(value, str) else None),
        confidence=(selected["confidence"] or 80) if selected else 0,
    )
    box = bounds(row)
    # Rereading uses the separated header and row so adjacent rows cannot supply the value.
    record = {
        "page": page.number,
        "engine": page.engine,
        "rect": box,
        "header_rect": header_box,
        "options": score_options,
        "selected": selected,
        "adjacent_row": last_row,
        "code_confidence": min(
            (b.confidence for b in inputs[where["code"]] if b.confidence is not None),
            default=None,
        ) if "code" in where else None,
    }
    return subject, record


LEGEND = re.compile(r"^(?:key to the (?:academic )?transcript|explanation of grades|grading and credit point systems)\b")
STUDENT_ID = re.compile(r"\bstudent\s+(?:id|number|code)\b", re.I)
CUMULATIVE_GPA = re.compile(
    r"\b(?:cumulative\s+gpa(?:\s*\(weighted\))?|(?:[A-Z]{2,6}\s+)?grade point avg\.?)"
    r"\s*:?\s*(\d+(?:[.,]\d+)?)",
    re.I,
)
TERM_GPA = re.compile(r"\bGPA:\s*(\d+(?:[.,]\d+)?)", re.I)
COURSE_LINE = re.compile(
    r"([A-Z]{2,8}\s+\d{2,4}[A-Z]?)\s+(.+?)\s+(\d{1,2}\.\d{1,2})\s+"
    r"([0-4]\.\d{1,2}|[A-F][+-]?)"
)


def _student_metadata(rows_by_page, result):
    values = result["extracted"]
    ids, cumulative, term = set(), set(), set()
    for rows in rows_by_page:
        for index, row in enumerate(rows):
            text = line_text(row)
            cells = phrases(row)
            for cell in cells:
                explicit_name = re.fullmatch(r"(?:student name|full name)\s*:\s*(.+)", cell.text, re.I)
                if explicit_name:
                    values["student_name"] = explicit_name[1]
            year = re.search(r"\bacademic year\s*[:：]?\s*(20\d{2}\s*[-–/]\s*20\d{2})\b", text, re.I)
            if year:
                values["academic_year"] = re.sub(r"\s*[-–/]\s*", "-", year[1])
            if index < 8:
                school = next((cell.text for cell in cells if re.fullmatch(
                    r"(?:University of [A-Za-z .'-]+|[A-Za-z .'-]+ High School)", cell.text, re.I
                )), None)
                if school:
                    values["school_name"] = school.title() if school.isupper() else school
            match = STUDENT_ID.search(text)
            if match:
                tail = re.match(r"\s*[:#]?\s*(\d{4,14})\b", text[match.end():])
                if tail:
                    ids.add(tail[1])
                elif index + 1 < len(rows):
                    label = next((box for box in row if normalize_label(box.text) == "student"), None)
                    below = rows[index + 1]
                    if label and below[0].rect[1] - label.rect[3] < 0.035:
                        candidates = [box.text for box in below
                                      if abs(box.rect[0] - label.rect[0]) < 0.025
                                      and re.fullmatch(r"\d{4,14}", box.text)]
                        if len(candidates) == 1:
                            ids.add(candidates[0])
                            if normalize_label(row[0].text) == "name" and values["student_name"] is None:
                                name = line_text([b for b in below if b.rect[2] < label.rect[0]])
                                if re.fullmatch(r"[^\W\d_]+(?:[ .'-]+[^\W\d_]+)+", name):
                                    values["student_name"] = name
            elif index + 1 < len(rows):
                name = re.match(r"^Student,\s*(.+)", cells[0].text, re.I)
                below = rows[index + 1][0]
                if name and abs(below.rect[0] - row[0].rect[0]) < 0.015 and re.fullmatch(r"\d{5,12}", below.text):
                    ids.add(below.text)
                    if values["student_name"] is None:
                        values["student_name"] = name[1].strip(" ,") or None
            for pattern, target in ((CUMULATIVE_GPA, cumulative), (TERM_GPA, term)):
                target.update(float(m[1].replace(",", ".")) for m in pattern.finditer(text))
    if len(ids) == 1:
        values["student_id"] = ids.pop()
    if len(cumulative) == 1 or (not cumulative and len(term) == 1):
        values["gpa"] = next(iter(cumulative or term))
    result["warnings"] = [
        w for w in result["warnings"]
        if not (w["code"] == "MISSING_REQUIRED_FIELD"
                and w["field"] in ("student_id", "student_name") and values[w["field"]])
    ]


def _unheaded_courses(rows):
    """Recover repeated, aligned course lines from a text page with two columns."""
    lanes = ([], [])
    for row in rows:
        for index, boxes in enumerate(([b for b in row if b.center[0] < 0.5],
                                       [b for b in row if b.center[0] >= 0.5])):
            match = COURSE_LINE.fullmatch(line_text(boxes))
            if not match or not any(char.isalpha() for char in match[2]):
                continue
            score = grade(match[4])
            if isinstance(score, (int, float)) and not 0 <= score <= 4:
                continue
            lanes[index].append((boxes, match, score))
    for lane in lanes:
        for boxes, match, score in lane:
            if sum(abs(other[-2].rect[2] - boxes[-2].rect[2]) <= 0.012
                   and abs(other[-1].rect[2] - boxes[-1].rect[2]) <= 0.012
                   for other, _, _ in lane) < 2:
                continue
            yield dict(code=match[1], name=match[2], credits=_transcript_number(match[3]),
                       score=None if isinstance(score, str) else score,
                       letter_grade=score if isinstance(score, str) else None, confidence=65)


def _reread_cell(document, page, region, row, header, alphabet, *, segmentation="7"):
    index = region.headers.index(header)
    left = max(region.rect[0], header.rect[0] - 0.025)
    right = (header.x + region.headers[index + 1].x) / 2 if index + 1 < len(region.headers) else region.rect[2]
    if header.field == "code" and index + 1 < len(region.headers):
        right = min(region.rect[2], region.headers[index + 1].rect[0] - 0.005)
    _, y0, _, y1 = bounds(row)
    pad = (y1 - y0) * 0.30
    if right <= left or y1 <= y0:
        return None
    image = document.render(page.number, (left, max(0, y0 - pad), right, min(1, y1 + pad)), zoom=2)
    gray = ImageOps.grayscale(image)
    mask = gray.point(lambda pixel: 255 if pixel < 165 else 0)
    ink = mask.getbbox()
    if not ink:
        return None
    glyphs = gray.crop(ink)
    if glyphs.height < 64:
        scale = min(64 / glyphs.height, 2600 / glyphs.width)
        if scale > 1:
            glyphs = glyphs.resize(
                (round(glyphs.width * scale), round(glyphs.height * scale)),
                Image.Resampling.LANCZOS,
            )
    image = ImageOps.expand(glyphs, border=14, fill=255)
    try:
        read = tesseract(image, segmentation=segmentation, alphabet=alphabet)
    except (RuntimeError, TimeoutExpired):
        return None
    if not read or min(box.confidence or 0 for box in read) < 70:
        return None
    return line_text(read), min(box.confidence for box in read)


def transcript(pages, *, document=None):
    rows_by_page = [visual_rows(page.boxes) for page in pages]
    included = [
        (page, rows) for page, rows in zip(pages, rows_by_page)
        if not any(LEGEND.match(normalize_label(line_text(row))) for row in rows[:12])
    ]
    line_blocks = [
        {"BlockType": "LINE", "Text": line_text(row), "Confidence": 80}
        for _, rows in included
        for row in rows
    ]
    result = parse_transcript({"Blocks": line_blocks})
    _student_metadata([rows for _, rows in included], result)
    subjects, evidence, unresolved = [], [], []
    reread_budget = 24
    for page, rows in included:
        start = len(subjects)
        regions = _table_regions(rows)
        for region in regions:
            left, _, right, top = region.rect
            body = [box for box in page.boxes
                    if left <= box.center[0] < right and top <= box.center[1] < region.bottom]
            last = None
            for row in visual_rows(body):
                normalized = normalize_label(line_text(row))
                if re.match(r"^(?:ehrs\b|qpts\b|any attempt to alter|grading scale|grade scale|end of (?:record|transcript))", normalized):
                    break
                if SUMMARY.match(normalized):
                    continue
                item = _extract_table_row(region.headers, row, page, region.rect, last)
                if item:
                    subject, record = item
                    if document is not None and page.engine == "TESSERACT":
                        for field, alphabet in (
                            ("code", "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-"),
                            ("credits", "0123456789.,"),
                            ("grade", "ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789+-,./%"),
                        ):
                            selected = record["selected"]
                            header = next((c for c in region.headers if (
                                c.field == field if field != "grade" else
                                selected is not None and c.x == selected["x"]
                            )), None)
                            missing = (selected is not None and (
                                selected["value"] is None
                                or selected["confidence"] is not None and selected["confidence"] < 75
                            ) if field == "grade" else subject[field] is None or (
                                field == "code" and (
                                    any(char.islower() for char in subject[field])
                                    or record["code_confidence"] is not None and record["code_confidence"] < 75
                                )
                            ))
                            if not header or not missing or not reread_budget:
                                continue
                            reread_budget -= 1
                            found = _reread_cell(document, page, region, row, header, alphabet)
                            if found is None:
                                found = _reread_cell(document, page, region, row, header, None,
                                                     segmentation="8")
                            if found is None:
                                continue
                            value, confidence = found
                            if field == "grade":
                                parsed = grade(value)
                                if parsed is not None and selected["value"] in (None, parsed):
                                    subject["letter_grade" if isinstance(parsed, str) else "score"] = parsed
                                    subject["confidence"] = max(confidence, selected["confidence"] or 0)
                                    selected.update(value=parsed, text=value, confidence=subject["confidence"])
                            elif field == "credits":
                                subject[field] = _transcript_number(value)
                            elif COURSE_CODE.fullmatch(value):
                                subject[field] = value
                                record["code_confidence"] = confidence
                            record.setdefault("cell_reread", {})[field] = {
                                "engine": "TESSERACT_SINGLE_LINE", "text": value, "confidence": confidence,
                            }
                    record["subject_index"] = len(subjects)
                    for field in ("code", "credits"):
                        if subject[field] is None and any(c.field == field for c in region.headers):
                            result["warnings"].append({
                                "code": "MISSING_REQUIRED_FIELD",
                                "field": f"subjects[{len(subjects)}].{field}",
                                "message": "Chưa đọc được ô đã xác định theo tiêu đề cột.",
                            })
                    if (page.engine == "TESSERACT" and subject["code"] and (
                            any(char.islower() for char in subject["code"])
                            or record["code_confidence"] is not None and record["code_confidence"] < 75)):
                        result["warnings"].append({
                            "code": "LOW_CONFIDENCE",
                            "field": f"subjects[{len(subjects)}].code",
                            "message": "Cần đối chiếu mã môn do chữ trong ô chưa đủ rõ.",
                        })
                    subjects.append(subject)
                    evidence.append(record)
                last = bounds(row)
        if not regions and page.engine == "PDF_TEXT":
            subjects.extend(_unheaded_courses(rows))
            if len(subjects) > start:
                result["warnings"].append({
                    "code": "GRADE_TABLE",
                    "field": "subjects",
                    "message": f"Trang {page.number}: nhận diện hàng môn theo vị trí, cần xác nhận cột điểm.",
                })
        if len(subjects) == start and page.boxes and not any(
            CUMULATIVE_GPA.search(line_text(row)) for row in rows
        ):
            unresolved.append(
                {"page": page.number, "engine": page.engine, "rect": bounds(page.boxes)}
            )
    result["extracted"]["subjects"] = subjects
    if subjects:
        result["warnings"] = [
            w for w in result["warnings"]
            if not (w.get("field") == "subjects" and w["code"] == "MISSING_REQUIRED_FIELD")
        ]
        scores = [s["confidence"] for s in subjects]
        result["confidence"] = sum(scores) / len(scores)
    return result, evidence, unresolved
