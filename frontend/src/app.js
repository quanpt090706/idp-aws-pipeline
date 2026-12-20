import { ApiError, DocumentApi } from "./api.js";
import { clearSession, completeLogin, idToken, isMockLoggedIn, loginUrl, logoutUrl, mockLogin } from "./auth.js";
import {
  displayValue, documentMessage, elapsedText, formatNumber, nextPollDelay, previewKind, safePreviewUrl,
  STATUS_LABELS, TERMINAL, validateFile, waitingStage,
} from "./format.js";
import { issueText, reviewEditor } from "./review.js";
import { MockApi } from "./mock.js";

const byId = id => document.getElementById(id);
const storage = sessionStorage;
const POLL_LIMIT = 20 * 60 * 1000;
const POLL_PAUSED_NOTICE = "Đã tạm dừng tự cập nhật. Chọn tài liệu hoặc bấm Làm mới để kiểm tra tiếp.";
let config;
let api;
let selectedId = null;
let nextCursor = null;
let cancelPolling = null;

function showNotice(message, isError = false) {
  const node = byId("notice");
  node.textContent = message;
  node.classList.toggle("error", isError);
  node.hidden = !message;
}

function friendlyError(error) {
  if (!(error instanceof ApiError)) return error?.message || "Đã có lỗi xảy ra. Hãy thử lại.";
  if (error.status === 403) return "Bạn không có quyền truy cập tài liệu này.";
  if (error.status === 404) return "Không tìm thấy tài liệu.";
  const messages = {
    SESSION_EXPIRED: "Phiên đăng nhập đã hết hạn. Hãy đăng nhập lại.",
    UNAUTHORIZED: "Phiên đăng nhập không hợp lệ. Hãy đăng nhập lại.",
    INVALID_FILE_NAME: "Tên tệp không hợp lệ.",
    UNSUPPORTED_FILE_TYPE: "Tệp không đúng định dạng PDF, JPG hoặc PNG.",
    INVALID_DOCUMENT_TYPE: "Loại tài liệu không hợp lệ.",
    INVALID_LANGUAGE: "Hãy chọn tiếng Việt, tiếng Anh hoặc tự nhận diện.",
    INVALID_DATE_ORDER: "Thứ tự ngày tháng không hợp lệ.",
    STALE_REVIEW: "Tài liệu đã được sửa ở nơi khác. Hãy làm mới trước khi xác nhận lại.",
    NOT_REVIEWABLE: "Chỉ xác nhận được tài liệu đã xử lý thành công hoặc cần kiểm tra.",
    REVIEW_TOO_LARGE: "Bản xác nhận quá lớn để lưu.",
    INVALID_INPUT: "Thông tin tài liệu không hợp lệ.",
    UPLOAD_FAILED: error.status === 412 ? "Tệp đã tồn tại. Hãy tải lên lại để tạo tài liệu mới." : "Tải tệp lên thất bại. Hãy thử lại.",
  };
  return messages[error.code] || "Không thể hoàn thành yêu cầu. Hãy thử lại.";
}

function handleError(error) {
  showNotice(friendlyError(error), true);
  if (error instanceof ApiError && error.status === 401) {
    clearSession(storage);
    stopPolling();
    showWorkspace(false);
  }
}

function showWorkspace(loggedIn) {
  if (!loggedIn) {
    selectedId = null;
    byId("result-content").replaceChildren();
    byId("result-status").hidden = true;
    byId("result-empty").hidden = false;
    byId("documents-list").replaceChildren();
  }
  byId("login-panel").hidden = loggedIn;
  byId("workspace").hidden = !loggedIn;
  byId("logout-button").hidden = !loggedIn || config?.mode === "ocr";
}

function node(tag, className, text) {
  const element = document.createElement(tag);
  if (className) element.className = className;
  if (text !== undefined) element.textContent = text;
  return element;
}

function statusPill(status) {
  const pill = node("span", `status-pill ${String(status || "").toLowerCase()}`, STATUS_LABELS[status] || status || "Không rõ");
  return pill;
}

function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.valueOf()) ? "—" : new Intl.DateTimeFormat("vi-VN", { dateStyle: "short", timeStyle: "short" }).format(date);
}

function renderList(documents, append = false) {
  const list = byId("documents-list");
  if (!append) list.replaceChildren();
  for (const doc of documents) {
    const item = node("li");
    const button = node("button", "document-item");
    button.type = "button";
    button.addEventListener("click", () => selectDocument(doc.document_id));
    button.append(node("span", "document-icon", doc.document_type === "INVOICE" ? "▤" : "▦"));
    const description = node("span", "document-text");
    description.append(node("span", "document-name", doc.file_name || "Tài liệu"));
    description.append(node("span", "document-meta", `${doc.document_type === "INVOICE" ? "Hóa đơn" : "Bảng điểm"} · ${formatDate(doc.created_at)}`));
    if (doc.confirmed_at) description.append(node("span", "document-meta confirmed", "Đã xác nhận"));
    button.append(description, statusPill(doc.status));
    item.append(button);
    list.append(item);
  }
  byId("documents-empty").hidden = list.children.length > 0;
}

async function loadDocuments(append = false, signal, latest) {
  const page = await api.list(append ? nextCursor : null);
  if (signal?.aborted) return;
  // The list index may lag the strongly consistent detail or confirmation response.
  if (latest) {
    const index = page.documents.findIndex(item => item.document_id === latest.document_id);
    const listed = page.documents[index];
    if (listed && (listed.review_version || 0) <= (latest.review_version || 0)) {
      page.documents[index] = latest;
    }
  }
  renderList(page.documents, append);
  nextCursor = page.next_cursor;
  byId("more-button").hidden = !nextCursor;
}

function field(label, value) {
  const box = node("div", "field");
  box.append(node("span", "field-label", label), node("span", "field-value", displayValue(value)));
  return box;
}

function table(headers, rows) {
  const wrapper = node("div", "table-scroll");
  const tableNode = node("table");
  const thead = node("thead");
  const headRow = node("tr");
  for (const header of headers) headRow.append(node("th", "", header));
  thead.append(headRow);
  const tbody = node("tbody");
  for (const row of rows) {
    const tr = node("tr");
    for (const value of row) tr.append(node("td", "", displayValue(value)));
    tbody.append(tr);
  }
  tableNode.append(thead, tbody);
  wrapper.append(tableNode);
  return wrapper;
}

function resultFields(doc, container) {
  const data = doc.extracted || {};
  const grid = node("div", "field-grid");
  if (doc.document_type === "INVOICE") {
    grid.append(
      field("Đơn vị bán", data.vendor_name ?? data.vendor),
      field("Số hóa đơn", data.invoice_number ?? data.invoice_no),
      field("Ngày hóa đơn", data.invoice_date),
      field("Tạm tính", formatNumber(data.subtotal)),
      field("Thuế", formatNumber(data.tax_amount)),
      field("Tổng tiền", `${formatNumber(data.total_amount)} ${data.currency || ""}`.trim()),
    );
    container.append(grid);
    if (Array.isArray(data.items) && data.items.length) {
      container.append(node("h3", "", "Sản phẩm / dịch vụ"));
      container.append(table(["Mô tả", "Số lượng", "Đơn giá", "Thành tiền"], data.items.map(item => [
        item.description, formatNumber(item.quantity ?? item.qty), formatNumber(item.unit_price), formatNumber(item.amount),
      ])));
    }
  } else {
    grid.append(
      field("Mã sinh viên", data.student_id), field("Họ tên", data.student_name),
      field("Trường", data.school_name), field("Năm học", data.academic_year),
      field("GPA", formatNumber(data.gpa)),
    );
    container.append(grid);
    if (Array.isArray(data.subjects) && data.subjects.length) {
      container.append(node("h3", "", "Kết quả môn học"));
      container.append(table(["Mã", "Môn học", "Tín chỉ", "Điểm", "Điểm chữ"], data.subjects.map(subject => [
        subject.code, subject.name, formatNumber(subject.credits), formatNumber(subject.score), subject.letter_grade,
      ])));
    }
  }
  if (typeof doc.confidence === "number") container.append(node("p", "result-message", `Độ tin cậy tổng thể: ${formatNumber(doc.confidence)}%`));
  const reviewedFields = new Set((doc.verification?.records || []).map(record => `${record.code}:${record.field}`));
  for (const info of [false, true]) {
    const messages = (doc.warnings || []).filter(w => (w.severity === "INFO") === info
      && !reviewedFields.has(`${w.code}:${w.field}`));
    if (!messages.length) continue;
    container.append(node("h3", "", info ? "Đã xử lý tự động" : "Cần kiểm tra"));
    const list = node("ul", info ? "info-list" : "warning-list");
    for (const warning of messages) list.append(node("li", "", issueText(warning)));
    container.append(list);
  }
}

function renderReview(doc, content) {
  const actions = node("div", "review-actions");
  const layout = node("div", "review-layout");
  const main = node("div", "review-main");
  const preview = node("aside", "review-preview");
  preview.hidden = true;
  const media = node("div", "review-preview-media");
  media.setAttribute("aria-live", "polite");
  const reload = node("button", "button button-secondary", "Tải lại bản gốc");
  reload.type = "button";
  reload.addEventListener("click", loadPreview);
  const previewHeading = node("div", "review-preview-heading");
  previewHeading.append(node("h3", "", "Bản gốc"), reload);
  preview.append(previewHeading, media);
  layout.append(main, preview);

  const kind = previewKind(doc.file_name);
  async function originalUrl() {
    const { url } = await api.original(doc.document_id);
    const safeUrl = safePreviewUrl(url, config.mode);
    if (!safeUrl) throw new Error("Không mở được bản gốc an toàn. Hãy thử lại.");
    return safeUrl;
  }

  async function loadPreview() {
    if (!kind || reload.disabled) return;
    preview.hidden = false;
    layout.classList.add("with-preview");
    reload.disabled = true;
    media.replaceChildren(node("p", "result-message", "Đang tải bản gốc…"));
    try {
      const url = await originalUrl();
      if (!layout.isConnected) return;
      const file = node(kind === "pdf" ? "iframe" : "img");
      file.setAttribute("referrerpolicy", "no-referrer");
      if (kind === "pdf") file.title = "Bản gốc";
      else file.alt = "Bản gốc";
      file.addEventListener("error", () => {
        if (file.isConnected) media.replaceChildren(node("p", "review-errors", "Không thể hiển thị bản gốc."));
      });
      file.src = url;
      media.replaceChildren(file);
    } catch (error) {
      if (!layout.isConnected) return;
      if (error instanceof ApiError && error.status === 401) handleError(error);
      else media.replaceChildren(node("p", "review-errors", friendlyError(error)));
    } finally {
      reload.disabled = false;
    }
  }

  const original = node("button", "button button-secondary", "Xem bản gốc ↗");
  original.type = "button";
  original.addEventListener("click", async () => {
    const tab = window.open("about:blank", "_blank");
    if (!tab) return showNotice("Hãy cho phép mở thẻ mới để xem bản gốc.", true);
    tab.opener = null;
    try {
      const url = await originalUrl();
      tab.location.replace(url);
    } catch (error) {
      tab.close();
      handleError(error);
    }
  });
  const sideBySide = node("button", "button button-secondary", "Xem bản gốc bên cạnh");
  sideBySide.type = "button";
  sideBySide.hidden = !kind;
  sideBySide.addEventListener("click", loadPreview);
  const edit = node("button", "button button-primary", doc.confirmed ? "Sửa bản xác nhận" : "Kiểm tra và xác nhận");
  edit.type = "button";
  edit.addEventListener("click", () => {
    let form = main.querySelector(".review-editor");
    if (!form) {
      form = reviewEditor(doc, async confirmed => {
        const { document: updated } = await api.confirm(doc.document_id, doc.review_version || 0, confirmed);
        if (main.isConnected) {
          renderDetail(updated);
          content.scrollIntoView({ block: "start" });
        }
        loadDocuments(false, undefined, updated).catch(handleError);
      }, error => {
        if (error.status === 401) handleError(error);
        return friendlyError(error);
      });
      main.prepend(form);
    }
    loadPreview();
    form.scrollIntoView({ block: "start" });
  });
  actions.append(original, sideBySide, edit);
  content.append(actions, layout);
  if (doc.confirmed) {
    main.append(node("h3", "confirmed", `Đã xác nhận · ${formatDate(doc.confirmed_at)}`));
    resultFields({ document_type: doc.document_type, extracted: doc.confirmed }, main);
    const previous = node("details", "ocr-original");
    previous.append(node("summary", "", "Xem kết quả OCR ban đầu và cảnh báo"));
    resultFields(doc, previous);
    main.append(previous);
  } else {
    main.append(node("h3", "", doc.status === "NEEDS_REVIEW" ? "Kết quả tạm thời" : "Kết quả tự động"));
    resultFields(doc, main);
  }
}

function renderVerification(doc, container) {
  const records = doc.verification?.records || [];
  if (!records.length) return;
  const sources = { PDF_TEXT: "PDF local", TESSERACT: "Tesseract", VIETOCR: "VietOCR", TEXTRACT: "Textract đã lưu" };
  const section = node("section", "verification");
  section.append(node("h3", "", "Đối chiếu vùng nghi ngờ"));
  for (const [index, review] of records.entries()) {
    const label = review.field === "total_amount" ? "Tổng tiền" : review.subject || "Cột điểm môn học";
    const area = node("details", "ocr-original");
    const heading = node("summary", "", `Trang ${review.page} · ${label}`);
    heading.append(node("span", "verification-reason", review.reason));
    area.append(heading);
    const values = node("div", "field-grid");
    values.append(field("Lượt đầu", formatNumber(review.before)));
    if (review.reread !== null && review.reread !== undefined) {
      values.append(field(`Đọc lại · ${sources[review.reread_source] || "OCR local"}`, formatNumber(review.reread)));
    } else if (review.attempted) {
      area.append(node("p", "", "Lượt đọc lại chưa xác nhận được giá trị."));
    }
    if (review.outcome === "corrected") values.append(field("Sau kiểm chứng", formatNumber(review.after)));
    area.append(values);
    if (config.mode === "ocr" && review.regions?.length) {
      const img = node("img", "verification-crop");
      img.setAttribute("alt", `Vùng đối chiếu trên trang ${review.page}`);
      area.addEventListener("toggle", () => {
        if (area.open && !img.getAttribute("src")) {
          img.src = `/local-ocr/documents/${encodeURIComponent(doc.document_id)}/verification/${index}.png`;
        }
      });
      area.append(img);
    }
    section.append(area);
  }
  container.append(section);
}

function renderDetail(doc, startedAt = Date.now()) {
  byId("result-empty").hidden = true;
  const content = byId("result-content");
  content.hidden = false;
  content.replaceChildren();
  const pill = byId("result-status");
  pill.hidden = false;
  pill.className = `status-pill ${String(doc.status || "").toLowerCase()}`;
  pill.textContent = STATUS_LABELS[doc.status] || doc.status;
  if (doc.confirmed) pill.textContent = "OCR · " + pill.textContent;
  const summary = node("div", "result-summary");
  summary.append(node("strong", "", doc.file_name || "Tài liệu"), node("small", "", formatDate(doc.updated_at)));
  content.append(summary);
  const languages = { vi: "Tiếng Việt", en: "Tiếng Anh", AUTO: "Tự nhận diện", UNKNOWN: "Chưa xác định", MIXED: "Song ngữ" };
  const orders = { AUTO: "Tự nhận diện", DMY: "Ngày/tháng/năm", MDY: "Tháng/ngày/năm", YMD: "Năm/tháng/ngày" };
  const settings = node("div", "field-grid");
  settings.append(
    field("Ngôn ngữ đã chọn", languages[doc.requested_language || "AUTO"]),
    field("Thứ tự ngày đã chọn", orders[doc.requested_date_order || "AUTO"]),
  );
  if (doc.detected_language) settings.append(field("Ngôn ngữ nhận diện", languages[doc.detected_language]));
  content.append(settings);
  if (doc.ocr_timing) {
    const routes = {
      NEW_LOCAL_OCR: doc.ocr_engine, PDF_TEXT: "Lớp chữ PDF",
      TEXTRACT_REPLAY: "Phát lại Textract", TEXTRACT_UNMEASURED: "Textract",
    };
    const measurement = node("div", "field-grid");
    if (doc.ocr_engine) measurement.append(field("Nguồn đọc", doc.ocr_source || routes[doc.measurement] || doc.ocr_engine));
    measurement.append(field("Thời gian local", `${formatNumber(doc.ocr_timing.elapsed_ms)} ms`));
    content.append(measurement);
    if (doc.diagnostic) content.append(node("p", "result-message", doc.diagnostic));
  }
  const message = documentMessage(doc);
  if (message) content.append(node("p", "result-message", message));
  renderVerification(doc, content);
  if (!TERMINAL.has(doc.status)) {
    const createdAt = Date.parse(doc.created_at);
    const elapsed = Date.now() - (Number.isNaN(createdAt) ? startedAt : createdAt);
    const waiting = node("div", "result-message waiting-detail");
    waiting.append(
      node("strong", "", waitingStage(doc.status) || "Hệ thống đang xử lý."),
      node("span", "", elapsedText(elapsed)),
    );
    if (elapsed > 60000) waiting.append(node("span", "", "Lần xử lý đầu tiên có thể mất vài phút."));
    content.append(waiting);
  }
  if (["SUCCEEDED", "NEEDS_REVIEW"].includes(doc.status)) renderReview(doc, content);
}

function stopPolling() {
  cancelPolling?.();
  cancelPolling = null;
}

function renderDetailMessage(message, retryId) {
  byId("result-empty").hidden = true;
  byId("result-status").hidden = true;
  const content = byId("result-content");
  content.hidden = false;
  const line = node("p", "result-message", message);
  line.setAttribute("role", retryId ? "alert" : "status");
  content.replaceChildren(line);
  if (retryId) {
    const retry = node("button", "button button-secondary", "Thử lại");
    retry.type = "button";
    retry.addEventListener("click", () => selectDocument(retryId));
    content.append(retry);
  }
}

function isTransient(error) {
  return error instanceof TypeError ||
    (error instanceof ApiError && (error.status === 429 || error.status >= 500));
}

async function selectDocument(id) {
  stopPolling();
  if (id !== selectedId || !byId("result-content").children.length || byId("result-status").hidden) {
    renderDetailMessage("Đang tải tài liệu…");
  }
  selectedId = id;
  if (byId("notice").textContent === POLL_PAUSED_NOTICE) showNotice("");

  const controller = new AbortController();
  const { signal } = controller;
  const startedAt = Date.now();
  const deadline = startedAt + POLL_LIMIT;
  let delay = 0;
  let pollTimer;
  let doc;
  const deadlineTimer = setTimeout(pause, POLL_LIMIT);

  function clearTimers() {
    clearTimeout(pollTimer);
    clearTimeout(deadlineTimer);
  }

  cancelPolling = () => {
    clearTimers();
    controller.abort();
  };

  function pause() {
    if (signal.aborted) return;
    stopPolling();
    if (doc) renderDetail(doc, startedAt);
    showNotice(POLL_PAUSED_NOTICE);
  }

  async function refreshDetail() {
    if (signal.aborted) return;
    if (Date.now() >= deadline) return pause();
    let latest;
    try {
      ({ document: latest } = await api.detail(id, signal));
    } catch (error) {
      if (signal.aborted) return;
      if (!isTransient(error)) {
        stopPolling();
        if (error instanceof ApiError && error.status === 401) handleError(error);
        else renderDetailMessage(friendlyError(error), id);
        return;
      }
    }
    if (signal.aborted) return;
    if (Date.now() >= deadline) return pause();
    doc = latest || doc;
    if (doc) renderDetail(doc, startedAt);
    if (doc && TERMINAL.has(doc.status)) {
      clearTimers();
      try { await loadDocuments(false, signal, doc); }
      catch (error) { if (!signal.aborted) handleError(error); }
      return;
    }
    delay = nextPollDelay(delay);
    pollTimer = setTimeout(refreshDetail, delay);
  }

  await refreshDetail();
}

async function init() {
  try {
    const response = await fetch("/config.json", { cache: "no-store" });
    if (!response.ok) throw new Error("Không tải được cấu hình ứng dụng.");
    config = await response.json();
    byId("mode-badge").textContent = { mock: "Bản demo", live: "Kết nối AWS", ocr: "OCR local" }[config.mode];
    byId("login-explanation").textContent = config.mode === "mock"
      ? "Đăng nhập demo để thử giao diện với dữ liệu mẫu."
      : "Đăng nhập an toàn bằng tài khoản Cognito của bạn.";
    if (config.mode === "live") await completeLogin(config, storage, fetch.bind(window), location);
    const loggedIn = config.mode === "ocr" || (config.mode === "mock" ? isMockLoggedIn(storage) : Boolean(idToken(storage)));
    api = config.mode === "mock"
      ? new MockApi(storage)
      : new DocumentApi(config.apiUrl, config.mode === "ocr" ? null : () => idToken(storage));
    showWorkspace(loggedIn);
    if (loggedIn) await loadDocuments();
  } catch (error) { handleError(error); }
}

byId("login-button").addEventListener("click", async () => {
  try {
    showNotice("");
    if (config.mode === "mock") {
      mockLogin(storage);
      showWorkspace(true);
      await loadDocuments();
    } else {
      location.assign(await loginUrl(config, storage, crypto, location));
    }
  } catch (error) { handleError(error); }
});

byId("logout-button").addEventListener("click", () => {
  stopPolling();
  const url = logoutUrl(config, storage, location);
  if (url) location.assign(url);
  else { showWorkspace(false); showNotice(""); }
});

byId("upload-form").addEventListener("submit", async event => {
  event.preventDefault();
  const button = byId("upload-button");
  button.disabled = true;
  try {
    showNotice("");
    const file = byId("document-file").files[0];
    const contentType = validateFile(file);
    const created = await api.create(file, byId("document-type").value, contentType, {
      language: byId("document-language").value,
      date_order: byId("date-order").value,
    });
    await api.upload(created, file);
    byId("upload-form").reset();
    showNotice("Đã tải tệp lên. Hệ thống đang xử lý tài liệu.");
    await loadDocuments();
    await selectDocument(created.document.document_id);
  } catch (error) { handleError(error); }
  finally { button.disabled = false; }
});

byId("refresh-button").addEventListener("click", async () => {
  try {
    await loadDocuments();
    if (selectedId) await selectDocument(selectedId);
  } catch (error) { handleError(error); }
});
byId("more-button").addEventListener("click", async () => {
  try { await loadDocuments(true); } catch (error) { handleError(error); }
});

await init();
