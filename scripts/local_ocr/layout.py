"""Read local text and keep each box in displayed, normalized page coordinates."""

import csv
import io
import os
import re
import subprocess
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from time import perf_counter

import pymupdf
from PIL import Image, ImageOps

from lambdas.parse.parsers.common import normalize_label
from lambdas.parse.parsers.inspection import inspect_document
from lambdas.parse.pdf_text import _ocr_reason
from lambdas.vi_ocr import handler as vi


@dataclass(frozen=True)
class Box:
    text: str
    rect: tuple[float, float, float, float]
    confidence: float | None = None

    @property
    def center(self):
        return ((self.rect[0] + self.rect[2]) / 2, (self.rect[1] + self.rect[3]) / 2)


@dataclass
class Page:
    number: int
    engine: str
    language: str
    boxes: list[Box]

    def raw(self):
        return asdict(self)


def bounds(boxes):
    return (
        min(b.rect[0] for b in boxes),
        min(b.rect[1] for b in boxes),
        max(b.rect[2] for b in boxes),
        max(b.rect[3] for b in boxes),
    )


def visual_rows(boxes):
    groups = []
    for box in sorted(boxes, key=lambda item: (item.center[1], item.rect[0])):
        if groups:
            anchor = groups[-1][0]
            height = min(box.rect[3] - box.rect[1], anchor.rect[3] - anchor.rect[1])
            if abs(box.center[1] - anchor.center[1]) <= height * 0.65:
                groups[-1].append(box)
                continue
        groups.append([box])
    return [sorted(row, key=lambda item: item.rect[0]) for row in groups]


def line_text(boxes):
    return " ".join(box.text for box in boxes)


def phrases(row):
    """Join nearby words but preserve wider spaces between table cells."""
    result = []
    for box in row:
        if result:
            prior = result[-1]
            height = min(box.rect[3] - box.rect[1], prior.rect[3] - prior.rect[1])
            if box.rect[0] - prior.rect[2] < height * 0.85:
                scores = [
                    x for x in (prior.confidence, box.confidence) if x is not None
                ]
                result[-1] = Box(
                    f"{prior.text} {box.text}",
                    bounds([prior, box]),
                    min(scores) if scores else None,
                )
                continue
        result.append(box)
    return result


def _normalized(rect, width, height):
    x0, y0, x1, y1 = rect
    return tuple(
        max(0.0, min(1.0, value))
        for value in (x0 / width, y0 / height, x1 / width, y1 / height)
    )


def tesseract(image, *, crop=False, sparse=True, language="en", segmentation=None, alphabet=None):
    buffer = io.BytesIO()
    ImageOps.grayscale(image).save(buffer, format="PNG")
    psm = segmentation or ("6" if crop else "11" if sparse else "3")
    command = [
        "tesseract",
        "stdin",
        "stdout",
        "-l",
        "vie+eng" if language == "vi" else "eng",
        "--psm",
        psm,
    ]
    local_data = Path(".tools/tessdata")
    if language == "vi" and all(
        (local_data / f"{tag}.traineddata").is_file() for tag in ("vie", "eng")
    ):
        command.extend(("--tessdata-dir", str(local_data)))
    if alphabet:
        command.extend(("-c", f"tessedit_char_whitelist={alphabet}"))
    # The custom tessdata directory may contain only the trained models, so
    # enable TSV without looking for the optional "tsv" config file.
    command.extend(("-c", "tessedit_create_tsv=1"))
    result = subprocess.run(
        command,
        input=buffer.getvalue(),
        capture_output=True,
        check=False,
        timeout=45,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
    )
    if result.returncode:
        raise RuntimeError(
            f"Tesseract: {result.stderr.decode(errors='replace').strip()[:300]}"
        )
    words = []
    for row in csv.DictReader(
        io.StringIO(result.stdout.decode(errors="replace")),
        delimiter="\t",
        quoting=csv.QUOTE_NONE,
    ):
        if row.get("level") != "5" or not row.get("text", "").strip():
            continue
        x, y, w, h = (int(row[key]) for key in ("left", "top", "width", "height"))
        if w and h:
            words.append(
                Box(
                    row["text"].strip(),
                    _normalized((x, y, x + w, y + h), *image.size),
                    max(0.0, float(row["conf"])),
                )
            )
    return words


def vietocr(image):
    # Keep pixel axes unchanged so a second engine can read the same crop.
    # The Lambda uses its existing deskew path.
    np, engine = vi._ocr_runtime()
    pixels = np.asarray(image, dtype=np.uint8)[:, :, ::-1].copy()
    prepared = engine.preprocess(pixels, deskew=False)
    width, height = prepared.shape[1], prepared.shape[0]
    output = []
    for line in engine.make_reader()(prepared):
        x, y = zip(*line["polygon"])
        score = line["confidence"]
        output.append(
            Box(
                line["text"].strip(),
                _normalized((min(x), min(y), max(x), max(y)), width, height),
                score * 100 if score is not None else None,
            )
        )
    return [box for box in output if box.text]


def vietnamese(text):
    folded = normalize_label(text)
    labels = (
        "hoa don",
        "thanh toan",
        "nguoi ban",
        "ma so thue",
        "bang diem",
        "tin chi",
        "mon hoc",
        "hoc ky",
        "tong tien",
        "diem thi",
    )
    return sum(label in folded for label in labels) >= 2 or bool(
        re.search(r"[ăđơưặậểễộợự]", text.lower())
    )


def invoice_language(boxes):
    lines = [line_text(row) for row in visual_rows(boxes)]
    signals = inspect_document(lines)
    if signals.language == "vi" or vietnamese(" ".join(lines)):
        return "vi"
    if signals.language == "en" and signals.document_type == "INVOICE":
        return "en"
    return None


def map_box(box, region):
    x, y, x1, y1 = region
    w, h = x1 - x, y1 - y
    a, b, c, d = box.rect
    return replace(box, rect=(x + w * a, y + h * b, x + w * c, y + h * d))


class Document:
    def __init__(self, content, content_type):
        self.pdf = (
            pymupdf.open(stream=content, filetype="pdf")
            if content_type == "application/pdf"
            else None
        )
        self.image = None
        if self.pdf is None:
            with Image.open(io.BytesIO(content), formats=["PNG", "JPEG"]) as image:
                if image.width * image.height > 30_000_000:
                    raise ValueError("Image exceeds the OCR pixel budget")
                self.image = ImageOps.exif_transpose(image).convert("RGB")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        if self.pdf is not None:
            self.pdf.close()

    @property
    def count(self):
        return len(self.pdf) if self.pdf is not None else 1

    def text(self, number, *, filter_background=False):
        if self.pdf is None:
            return []
        page = self.pdf[number - 1]
        flags = pymupdf.TEXTFLAGS_WORDS & ~pymupdf.TEXT_USE_CID_FOR_UNKNOWN_UNICODE
        background = set()
        if filter_background:
            text_page = page.get_text("dict", flags=flags)
            for block in text_page["blocks"]:
                for index, line in enumerate(block.get("lines", [])):
                    spans = line["spans"]
                    words = " ".join(span["text"] for span in spans).split()
                    # Repeated white security text can overlap the real table.
                    if (len(words) >= 8 and len(set(words)) * 2 <= len(words)
                            and all(span["color"] == 0xFFFFFF for span in spans)):
                        background.add((block["number"], index))
        result = []
        for *coords, word, block, line, _ in page.get_text("words", flags=flags):
            if (block, line) in background:
                continue
            rect = pymupdf.Rect(coords) * page.rotation_matrix
            result.append(
                Box(word, _normalized(rect, page.rect.width, page.rect.height))
            )
        return result

    def render(self, number, region=(0, 0, 1, 1), *, zoom=1):
        a, b, c, d = region
        if self.pdf is None:
            image = self.image
            cropped = image.crop(
                (
                    round(image.width * a),
                    round(image.height * b),
                    round(image.width * c),
                    round(image.height * d),
                )
            )
            cropped.thumbnail((2600, 2600))
            if zoom > 1 and min(cropped.size) < 120:
                cropped = cropped.resize(
                    tuple(max(1, round(size * zoom)) for size in cropped.size),
                    Image.Resampling.BICUBIC,
                )
            return cropped
        page = self.pdf[number - 1]
        rect = pymupdf.Rect(
            a * page.rect.width,
            b * page.rect.height,
            c * page.rect.width,
            d * page.rect.height,
        )
        scale = min(2.6 * zoom, 2600 / max(rect.width, rect.height))
        pix = page.get_pixmap(
            matrix=pymupdf.Matrix(scale, scale),
            clip=rect,
            colorspace=pymupdf.csRGB,
            alpha=False,
        )
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)

    def read(self, language, timings, *, invoice=False):
        pages = []
        timings.update(tesseract_ms=0.0, local_vietocr_ms=0.0, language_probe_ms=0.0)
        for number in range(1, self.count + 1):
            start = perf_counter()
            boxes = self.text(number, filter_background=not invoice)
            text = line_text(boxes)
            use_text = not _ocr_reason(text)
            if use_text and invoice:
                use_text = bool(vi._text_cells(self.pdf[number - 1]))
            timings["pdf_text_ms"] += (perf_counter() - start) * 1000
            if use_text:
                local_language = "vi" if language == "vi" or vietnamese(text) else "en"
                pages.append(Page(number, "PDF_TEXT", local_language, boxes))
                continue
            start = perf_counter()
            image = self.render(number)
            timings["render_ms"] += (perf_counter() - start) * 1000
            timings["ocr_pages"] += 1
            if language != "vi":
                start = perf_counter()
                boxes = tesseract(image, sparse=not invoice, segmentation=None if invoice else "6")
                timings["tesseract_ms"] += (perf_counter() - start) * 1000
            if invoice and language == "AUTO":
                pages.append(self._read_auto_invoice_image(number, image, boxes, timings))
                continue
            local_language = (
                "vi"
                if language == "vi"
                or (language == "AUTO" and vietnamese(line_text(boxes)))
                else "en"
            )
            engine = "TESSERACT"
            if local_language == "vi":
                start = perf_counter()
                boxes = vietocr(image)
                timings["local_vietocr_ms"] += (perf_counter() - start) * 1000
                engine = "VIETOCR"
            pages.append(Page(number, engine, local_language, boxes))
        return pages

    @staticmethod
    def _read_auto_invoice_image(number, image, first_read, timings):
        language = invoice_language(first_read)
        if language is None:
            start = perf_counter()
            try:
                bilingual = tesseract(image, language="vi", segmentation="11")
            except (RuntimeError, subprocess.TimeoutExpired):
                bilingual = []
            finally:
                timings["language_probe_ms"] += (perf_counter() - start) * 1000
            language = invoice_language(bilingual)
        if language == "en":
            return Page(number, "TESSERACT", "en", first_read)

        # The first pass often loses the Vietnamese diacritics or drops entire
        # rows. Let VietOCR supply language evidence when the probes disagree.
        start = perf_counter()
        try:
            vietnamese_read = vietocr(image)
        except (RuntimeError, OSError):
            if language == "vi":
                raise
            vietnamese_read = []
        finally:
            timings["local_vietocr_ms"] += (perf_counter() - start) * 1000
        if language == "vi" or invoice_language(vietnamese_read) == "vi":
            return Page(number, "VIETOCR", "vi", vietnamese_read)
        return Page(number, "TESSERACT", "en", first_read)
