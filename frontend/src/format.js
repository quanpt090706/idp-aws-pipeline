export const TERMINAL = new Set(["SUCCEEDED", "NEEDS_REVIEW", "FAILED", "REJECTED"]);

export const STATUS_LABELS = {
  UPLOAD_PENDING: "Chờ tải lên",
  QUEUED: "Đang xếp hàng",
  PROCESSING: "Đang xử lý",
  SUCCEEDED: "Đạt kiểm tra tự động",
  NEEDS_REVIEW: "Cần kiểm tra",
  FAILED: "Xử lý thất bại",
  REJECTED: "Tệp bị từ chối",
};

const REJECT_LABELS = {
  UNSUPPORTED_EXTENSION: "Định dạng tệp không được hỗ trợ.",
  FILE_EMPTY: "Tệp không có dữ liệu.",
  FILE_TOO_LARGE: "Tệp vượt quá 10 MiB.",
  CONTENT_MISMATCH: "Nội dung tệp không khớp định dạng đã chọn.",
  PDF_ENCRYPTED: "Tệp PDF có mật khẩu. Hãy gỡ mật khẩu rồi tải lên lại.",
  PDF_CORRUPT: "Tệp PDF bị hỏng hoặc không đọc được.",
  CONTENT_TYPE_MISMATCH: "Loại tệp khai báo không khớp với nội dung tệp.",
  INVALID_DOCUMENT_TYPE: "Loại tài liệu không hợp lệ.",
};

const CONTENT_TYPES = {
  pdf: "application/pdf",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  png: "image/png",
};

const WAITING_STAGES = {
  UPLOAD_PENDING: "Đang chờ tải tệp lên",
  QUEUED: "Đã vào hàng chờ xử lý",
  PROCESSING: "Đang nhận dạng nội dung (OCR)",
};

export function waitingStage(status) {
  return WAITING_STAGES[status] || "";
}

export function elapsedText(ms) {
  const seconds = Math.max(0, Math.floor(ms / 1000));
  return `Đã chờ ${Math.floor(seconds / 60)} phút ${seconds % 60} giây`;
}

export function nextPollDelay(previous = 0) {
  return Math.min(15000, Math.max(3000, previous * 1.5));
}

export function previewKind(fileName) {
  if (/\.pdf$/i.test(fileName)) return "pdf";
  if (/\.(?:jpe?g|png)$/i.test(fileName)) return "image";
  return null;
}

export function safePreviewUrl(url, mode) {
  if (typeof url !== "string") return null;
  let parsed;
  try { parsed = new URL(url, mode === "ocr" ? globalThis.location?.origin : undefined); }
  catch { return null; }
  if (mode === "live" && parsed.protocol === "https:" && parsed.hostname.endsWith(".amazonaws.com")) {
    return parsed.href;
  }
  if (mode === "mock") {
    if (parsed.protocol === "blob:" && parsed.pathname) return parsed.href;
    if (/^data:(?:image\/[a-z0-9.+-]+|application\/pdf)[;,]/i.test(parsed.href)) return parsed.href;
  }
  if (mode === "ocr" && parsed.origin === globalThis.location?.origin
      && /^\/local-ocr\/documents\/[a-f0-9-]{36}\/file$/.test(parsed.pathname)) return parsed.href;
  return null;
}

export function validateFile(file) {
  if (!file) throw new Error("Hãy chọn một tệp.");
  if (!file.size) throw new Error("Tệp không có dữ liệu.");
  if (file.size > 10 * 1024 * 1024) throw new Error("Tệp vượt quá 10 MiB.");
  if (!file.name || file.name.length > 255 || /[\\/\u0000-\u001f\u007f]/u.test(file.name)) {
    throw new Error("Tên tệp không hợp lệ.");
  }
  const extension = file.name.split(".").pop()?.toLowerCase();
  const contentType = CONTENT_TYPES[extension];
  if (!contentType || (file.type && file.type !== contentType)) {
    throw new Error("Chỉ nhận PDF, JPG hoặc PNG đúng định dạng.");
  }
  return contentType;
}

export function documentMessage(doc) {
  if (doc.error_code === "TEXTRACT_CACHE_MISS") return "Chưa có kết quả Textract cho tệp này";
  if (doc.error_code === "LOCAL_PROCESSING_ERROR") return "OCR local gặp lỗi. Xem thông tin chẩn đoán bên dưới.";
  if (doc.status === "REJECTED") return REJECT_LABELS[doc.reject_reason] || "Tệp không được chấp nhận.";
  if (doc.status === "FAILED") return "Hệ thống chưa xử lý được tài liệu. Hãy thử lại sau.";
  if (doc.confirmed_at) return "";
  if (doc.status === "NEEDS_REVIEW") return "Kết quả cần được kiểm tra trước khi sử dụng.";
  return "";
}

export function formatNumber(value) {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "number") return new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 6 }).format(value);
  return String(value);
}

export function displayValue(value) {
  if (value === null || value === undefined || value === "") return "—";
  return String(value);
}

export function warningText(warning) {
  if (typeof warning === "string") return warning;
  if (warning?.severity === "INFO") return warning.message;
  if (warning?.field === "invoice_date" && warning.raw_value) {
    const options = Array.isArray(warning.candidates) ? warning.candidates.join(" hoặc ") : "";
    const detail = options ? ` Có thể là ${options}.` : "";
    return `${warning.message || "Hãy kiểm tra ngày hóa đơn."} Bản gốc ghi “${warning.raw_value}”.${detail}`;
  }
  if (warning && typeof warning === "object") return warning.message || warning.code || "Cần kiểm tra kết quả.";
  return "Cần kiểm tra kết quả.";
}
