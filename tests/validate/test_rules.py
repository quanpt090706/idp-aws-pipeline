import pytest

import rules
from helpers import JPG_BYTES, PDF_BYTES, PNG_BYTES

MAX = 10 * 1024 * 1024


@pytest.mark.parametrize("name", ["a.pdf", "a.PDF", "a.jpg", "a.JPEG", "a.png", "a.b.c.pdf"])
def test_basic_accepts_allowed_extensions(name):
    assert rules.validate_basic(name, 1000, MAX).ok


@pytest.mark.parametrize("name", ["a.exe", "a.zip", "a.docx", "a", "a.", ".pdf.exe", "a.tiff"])
def test_basic_rejects_other_extensions(name):
    r = rules.validate_basic(name, 1000, MAX)
    assert not r.ok and r.reason == rules.UNSUPPORTED_EXTENSION


def test_basic_size_boundaries():
    assert rules.validate_basic("a.pdf", MAX, MAX).ok  # đúng bằng giới hạn: được
    assert rules.validate_basic("a.pdf", MAX + 1, MAX).reason == rules.FILE_TOO_LARGE
    assert rules.validate_basic("a.pdf", 0, MAX).reason == rules.FILE_EMPTY


def test_extension_checked_before_size():
    assert rules.validate_basic("a.exe", MAX * 5, MAX).reason == rules.UNSUPPORTED_EXTENSION


@pytest.mark.parametrize(
    "name,header",
    [("a.pdf", PDF_BYTES[:16]), ("a.jpg", JPG_BYTES[:16]), ("a.jpeg", JPG_BYTES[:16]), ("a.png", PNG_BYTES[:16])],
)
def test_content_matches_extension(name, header):
    assert rules.validate_content(name, header).ok


@pytest.mark.parametrize(
    "name,header",
    [
        ("a.pdf", PNG_BYTES[:16]),  # đổi đuôi png -> pdf
        ("a.png", PDF_BYTES[:16]),
        ("a.jpg", b"MZ\x90\x00" + b"\x00" * 12),  # file .exe đổi đuôi
        ("a.pdf", b""),  # rỗng
        ("a.pdf", b"<html>"),
    ],
)
def test_content_mismatch(name, header):
    r = rules.validate_content(name, header)
    assert not r.ok and r.reason == rules.CONTENT_MISMATCH


@pytest.mark.parametrize("t", ["INVOICE", "TRANSCRIPT"])
def test_document_type_ok(t):
    assert rules.validate_document_type(t).ok


@pytest.mark.parametrize("t", [None, "", "invoice", "RECEIPT"])
def test_document_type_invalid(t):
    assert rules.validate_document_type(t).reason == rules.INVALID_DOCUMENT_TYPE


def test_pdf_structure_accepts_valid_and_rejects_garbage():
    assert rules.validate_pdf_structure(PDF_BYTES).ok
    bad = rules.validate_pdf_structure(b"%PDF-1.7\n" + b"\x00" * 64)
    assert (bad.ok, bad.reason) == (False, rules.PDF_CORRUPT)


@pytest.mark.parametrize("name,declared,ok", [
    ("a.pdf", "application/pdf", True),
    ("a.JPG", "image/jpeg", True),
    ("a.jpeg", "IMAGE/JPEG; q=1", False),
    ("a.png", None, False),
    ("a.png", "image/jpeg", False),
])
def test_declared_type(name, declared, ok):
    assert rules.validate_declared_type(name, declared).ok is ok


def test_pdf_check_rejects_compressed_garbage_xref():
    """Xref stream nén ~25 MB số 0 không phải PDF hợp lệ: từ chối PDF_CORRUPT."""
    import zlib

    bomb = zlib.compress(b"0" * (25 * 1024 * 1024), 9)
    body = (b"%PDF-1.7\n1 0 obj\n<< /Type /XRef /Size 2 /W [1 1 1] /Filter /FlateDecode /Length "
            + str(len(bomb)).encode() + b" >>\nstream\n" + bomb + b"\nendstream\nendobj\n"
            + b"startxref\n9\n%%EOF\n")
    result = rules.validate_pdf_structure(body)
    assert (result.ok, result.reason) == (False, rules.PDF_CORRUPT)


def test_pdf_check_applies_decompression_cap_while_parsing(monkeypatch):
    """Trần giải nén 20 MB phải có hiệu lực trong lúc pypdf đọc file (chống bom nén)."""
    import pypdf

    seen = {}
    real_reader = pypdf.PdfReader

    def spy(*args, **kwargs):
        config = pypdf.get_configuration()
        seen["zlib"] = config.zlib_maximum_output_length
        seen["declared"] = config.maximum_declared_stream_length
        return real_reader(*args, **kwargs)

    monkeypatch.setattr(pypdf, "PdfReader", spy)
    assert rules.validate_pdf_structure(PDF_BYTES).ok
    assert seen == {"zlib": rules.PDF_MAX_DECOMPRESSED_BYTES, "declared": rules.PDF_MAX_DECOMPRESSED_BYTES}
    # Ra khỏi hàm thì cấu hình mặc định được trả lại.
    assert pypdf.get_configuration().zlib_maximum_output_length == 75_000_000


def test_aes256_pdf_without_crypto_library_is_reported_as_encrypted(monkeypatch):
    """Trên Lambda không có cryptography: pypdf ném DependencyError khi gặp AES-256."""
    import pypdf
    from pypdf.errors import DependencyError

    def no_crypto(*args, **kwargs):
        raise DependencyError("cryptography is required for AES algorithm")

    monkeypatch.setattr(pypdf, "PdfReader", no_crypto)
    encrypted = PDF_BYTES.replace(b"trailer\n<<", b"trailer\n<< /Encrypt 9 0 R")
    assert rules.validate_pdf_structure(encrypted).reason == rules.PDF_ENCRYPTED
    escaped = PDF_BYTES.replace(b"trailer\n<<", b"trailer\n<< /Encr#79pt 9 0 R")
    assert rules.validate_pdf_structure(escaped).reason == rules.PDF_ENCRYPTED
    assert rules.validate_pdf_structure(PDF_BYTES).reason == rules.PDF_CORRUPT


def test_real_aes256_pdf_is_rejected():
    import io

    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter()
    writer.append(PdfReader(io.BytesIO(PDF_BYTES)))
    writer.encrypt(user_password="secret", owner_password="owner", algorithm="AES-256")
    out = io.BytesIO()
    writer.write(out)
    assert rules.validate_pdf_structure(out.getvalue()).reason == rules.PDF_ENCRYPTED


def test_memory_error_is_not_reported_as_corrupt(monkeypatch):
    import pypdf

    def exhausted(*args, **kwargs):
        raise MemoryError

    monkeypatch.setattr(pypdf, "PdfReader", exhausted)
    with pytest.raises(MemoryError):
        rules.validate_pdf_structure(PDF_BYTES)


@pytest.mark.parametrize("raw,expected", [
    (b"<< /Encrypt 5 0 R >>", True), (b"<< /Encr#79pt 5 0 R >>", True),
    (b"<< /#45#6E#63#72#79#70#74 5 0 R >>", True), (b"<< /encrypt 5 0 R >>", False),
    (b"<< /Encode 5 0 R >>", False), (b"/A#41" * 200_000, False),
    (b"<< /EncryptMetadata false >>", False), (b"<< /Encr#79pt#65d 1 >>", False),
    (b"<</Encrypt<</V 5>>>>", True), (b"/Encrypt", True), (b"<< /Encrypt/Foo >>", True),
])
def test_encrypt_key_detection(raw, expected):
    assert rules._has_encrypt_key(raw) is expected


def test_unrelated_dependency_error_is_not_reported_as_encrypted(monkeypatch):
    """DependencyError khác (brotli, jbig2) không phải PDF có mật khẩu dù file có /Encrypt."""
    import pypdf
    from pypdf.errors import DependencyError

    def no_brotli(*args, **kwargs):
        raise DependencyError("brotli is required for BrotliDecode.")

    monkeypatch.setattr(pypdf, "PdfReader", no_brotli)
    encrypted = PDF_BYTES.replace(b"trailer\n<<", b"trailer\n<< /Encrypt 9 0 R")
    assert rules.validate_pdf_structure(encrypted).reason == rules.PDF_CORRUPT
