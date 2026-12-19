"""Quy tắc chấp nhận / từ chối file. Hàm thuần (không gọi AWS) nên test rất dễ."""
import io
import logging
import re
from dataclasses import dataclass
from typing import Optional

# --- Quy tắc nghiệp vụ (chốt ở Giai đoạn 0) -------------------------------------------------
ALLOWED_EXTENSIONS = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
ALLOWED_DOCUMENT_TYPES = {"INVOICE", "TRANSCRIPT"}
HEADER_BYTES = 16  # số byte đầu file cần đọc để kiểm tra "magic bytes"
PDF_MAX_DECOMPRESSED_BYTES = 20 * 1024 * 1024  # trần giải nén mỗi stream khi kiểm tra cấu trúc PDF
PDF_MAX_OBJECTS = 200_000  # trần số mục xref khi đọc/khôi phục (mặc định pypdf 2 triệu)
PDF_MAX_PAGES = 20_000  # trần số nút cây trang; Textract async chỉ nhận tối đa 3.000 trang

# --- Mã lý do từ chối (lưu vào DynamoDB.reject_reason, UI map sang tiếng Việt) --------------
UNSUPPORTED_EXTENSION = "UNSUPPORTED_EXTENSION"
FILE_EMPTY = "FILE_EMPTY"
FILE_TOO_LARGE = "FILE_TOO_LARGE"
CONTENT_MISMATCH = "CONTENT_MISMATCH"
INVALID_DOCUMENT_TYPE = "INVALID_DOCUMENT_TYPE"
CONTENT_TYPE_MISMATCH = "CONTENT_TYPE_MISMATCH"
PDF_ENCRYPTED = "PDF_ENCRYPTED"
PDF_CORRUPT = "PDF_CORRUPT"


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: Optional[str] = None
    detail: Optional[str] = None


OK = ValidationResult(ok=True)


def get_extension(file_name: str) -> str:
    dot = file_name.rfind(".")
    return file_name[dot:].lower() if dot != -1 else ""


def content_type_for(file_name: str) -> Optional[str]:
    return ALLOWED_EXTENSIONS.get(get_extension(file_name))


def detect_format(header: bytes) -> Optional[str]:
    """Nhận diện định dạng thật từ byte đầu file (không tin đuôi file)."""
    if header.startswith(b"%PDF-"):
        return "application/pdf"
    if header.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    return None


def validate_document_type(document_type: Optional[str]) -> ValidationResult:
    if not isinstance(document_type, str) or document_type not in ALLOWED_DOCUMENT_TYPES:
        return ValidationResult(False, INVALID_DOCUMENT_TYPE, "document_type must be INVOICE or TRANSCRIPT")
    return OK


def validate_basic(file_name: str, size: int, max_size: int) -> ValidationResult:
    """Kiểm tra rẻ (không cần đọc file): đuôi file + kích thước."""
    ext = get_extension(file_name)
    if ext not in ALLOWED_EXTENSIONS:
        return ValidationResult(False, UNSUPPORTED_EXTENSION, f"extension={ext or '(none)'}")
    if size <= 0:
        return ValidationResult(False, FILE_EMPTY, "size=0")
    if size > max_size:
        return ValidationResult(False, FILE_TOO_LARGE, f"size={size} max={max_size}")
    return OK


def validate_content(file_name: str, header: bytes) -> ValidationResult:
    """Kiểm tra byte đầu file khớp với đuôi file (chặn file giả mạo / hỏng ngay từ đầu)."""
    expected = content_type_for(file_name)
    detected = detect_format(header)
    if detected is None or detected != expected:
        return ValidationResult(False, CONTENT_MISMATCH, f"expected={expected} detected={detected}")
    return OK


def validate_declared_type(file_name: str, declared: Optional[str]) -> ValidationResult:
    """Content-Type lưu trên S3 phải khớp đuôi file.

    TV1 ký URL upload kèm đúng Content-Type; Lambda OCR đối chiếu lại giá trị này,
    nên lệch ở đây sẽ làm workflow FAILED muộn. Từ chối sớm để người dùng biết lý do.
    """
    expected = content_type_for(file_name)
    # So khớp nguyên văn: Lambda OCR so sánh đúng chuỗi Content-Type của object với giá trị
    # trong message, nên chấp nhận biến thể (chữ hoa, tham số) ở đây sẽ làm workflow FAILED sau.
    if declared != expected:
        return ValidationResult(False, CONTENT_TYPE_MISMATCH, f"expected={expected} declared={declared or '(none)'}")
    return OK


# Tên /Encrypt, mỗi ký tự có thể viết thường hoặc bằng mã thoát #xx (ví dụ /Encr#79pt).
# Dò trực tiếp trên dữ liệu gốc, không giải mã cả file (tránh nhân đôi bộ nhớ với file 10 MiB).
def _escaped(char: int) -> bytes:
    """Ký tự tên PDF hoặc mã thoát #xx của nó; chỉ chữ số hex không phân biệt hoa thường."""
    hex_digits = b"".join(b"[%s%s]" % (d.lower(), d.upper()) if d.isalpha() else d
                          for d in (bytes([x]) for x in b"%02x" % char))
    return b"(?:" + re.escape(bytes([char])) + b"|#" + hex_digits + b")"


# Tên phải kết thúc bằng ký tự phân cách PDF (hoặc hết dữ liệu), để /EncryptMetadata không bị tính.
_ENCRYPT_NAME = re.compile(b"/" + b"".join(_escaped(c) for c in b"Encrypt")
                           + rb"(?=[\x00\t\n\x0c\r ()<>\[\]{}/%]|\Z)")


def _has_encrypt_key(data: bytes) -> bool:
    return _ENCRYPT_NAME.search(data) is not None


def validate_pdf_structure(data: bytes) -> ValidationResult:
    """PDF phải mở được, không mã hóa và có ít nhất 1 trang.

    Textract và OCR tiếng Việt đều không đọc được PDF có mật khẩu; PDF bị cắt cụt
    thì Textract trả lỗi sau khi đã tốn một lượt gọi. Mọi PDF có từ điển /Encrypt
    đều bị từ chối, kể cả loại chỉ có mật khẩu chủ sở hữu.
    """
    from pypdf import PdfReader, apply_configuration
    from pypdf.errors import DependencyError, FileNotDecryptedError

    logging.getLogger("pypdf").setLevel(logging.ERROR)
    # Chỉ đọc cấu trúc (xref, object stream, cây trang), không giải nén nội dung trang.
    # Hạ trần giải nén mặc định (75 MB/stream) để file cố tình "bom nén" không làm
    # Lambda 256 MB hết bộ nhớ.
    limit = PDF_MAX_DECOMPRESSED_BYTES
    try:
        with apply_configuration(
            maximum_declared_stream_length=limit, zlib_maximum_output_length=limit,
            lzw_maximum_output_length=limit, run_length_maximum_output_length=limit,
            brotli_maximum_output_length=limit, ascii85_maximum_output_length=limit,
            array_based_stream_maximum_output_length=limit, jbig2_maximum_output_length=limit,
            # Ngân sách cho toàn file: Lambda chỉ có 256 MB và 30 giây.
            stream_decoding_work_maximum_length=4 * limit, stream_parsing_work_maximum_count=500_000,
            page_tree_maximum_depth=50, page_tree_maximum_entries=PDF_MAX_PAGES,
            page_tree_maximum_page_entries=PDF_MAX_PAGES,
        ):
            reader = PdfReader(
                io.BytesIO(data), strict=False,
                xref_stream_maximum_entries=PDF_MAX_OBJECTS, xref_rebuild_maximum_entries=PDF_MAX_OBJECTS,
                root_object_recovery_limit=1_000,
            )
            if reader.is_encrypted:
                return ValidationResult(False, PDF_ENCRYPTED, "encrypted=true")
            pages = len(reader.pages)
    except FileNotDecryptedError:
        return ValidationResult(False, PDF_ENCRYPTED, "encrypted=true")
    except DependencyError as error:
        # Layer không kèm thư viện cryptography: PDF AES-256 báo DependencyError khi mở.
        # Có từ điển /Encrypt thì vẫn là PDF có mật khẩu, không phải file hỏng.
        if "cryptography" in str(error).lower() and _has_encrypt_key(data):
            return ValidationResult(False, PDF_ENCRYPTED, "encrypted=true")
        return ValidationResult(False, PDF_CORRUPT, "error=DependencyError")
    except MemoryError:
        # Không đủ bộ nhớ không có nghĩa là file hỏng: để Lambda lỗi, retry rồi vào
        # validate-failures (có alarm) thay vì ghi REJECTED sai lý do.
        raise
    except Exception as error:  # pypdf ném nhiều loại lỗi khác nhau cho file hỏng
        return ValidationResult(False, PDF_CORRUPT, f"error={type(error).__name__}")
    if pages < 1:
        return ValidationResult(False, PDF_CORRUPT, "pages=0")
    return OK
