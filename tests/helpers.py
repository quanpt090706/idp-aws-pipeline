"""Hàm dựng dữ liệu giả dùng chung cho các test."""
from urllib.parse import quote_plus



def minimal_pdf(text: str = "test") -> bytes:
    """PDF 1 trang hợp lệ (xref đúng offset) để Validate mở được bằng pypdf."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode("latin-1")
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, xref)
    return bytes(out)


PDF_BYTES = minimal_pdf()
CONTENT_TYPES = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}


def content_type_of(file_name: str) -> str:
    """Content-Type đúng như URL ký của TV1 (theo đuôi file)."""
    dot = file_name.rfind(".")
    return CONTENT_TYPES.get(file_name[dot:].lower() if dot != -1 else "", "application/octet-stream")
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
JPG_BYTES = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def make_s3_event(bucket: str, key: str, size: int = 1234, event_name: str = "ObjectCreated:Put", etag: str = "abc123") -> dict:
    """Event giống hệt S3 gửi cho Lambda (key được URL-encode như thật)."""
    return {
        "Records": [
            {
                "eventVersion": "2.1",
                "eventSource": "aws:s3",
                "eventName": event_name,
                "s3": {
                    "bucket": {"name": bucket},
                    "object": {"key": quote_plus(key, safe="/"), "size": size, "eTag": etag},
                },
            }
        ]
    }


def make_sqs_record(body: str, message_id: str = "m-1") -> dict:
    return {"messageId": message_id, "body": body}
