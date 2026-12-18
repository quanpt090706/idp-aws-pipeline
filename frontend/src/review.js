import { warningText } from "./format.js";

const labels = {
  vendor_name: "Đơn vị bán", invoice_number: "Số hóa đơn", invoice_date: "Ngày hóa đơn",
  currency: "Tiền tệ", subtotal: "Tạm tính", tax_amount: "Thuế", total_amount: "Tổng tiền",
  items: "Sản phẩm / dịch vụ", description: "Mô tả", quantity: "Số lượng", unit_price: "Đơn giá", amount: "Thành tiền",
  student_id: "Mã sinh viên", student_name: "Họ tên", school_name: "Trường", academic_year: "Năm học", gpa: "GPA",
  subjects: "Môn học", code: "Mã môn", name: "Tên môn", credits: "Tín chỉ", score: "Điểm", letter_grade: "Điểm chữ",
  language: "Ngôn ngữ", document_type: "Loại tài liệu", document: "Tài liệu",
};
const numeric = new Set(["subtotal", "tax_amount", "total_amount", "quantity", "unit_price", "amount", "gpa", "credits", "score"]);
const required = new Set(["vendor_name", "invoice_date", "currency", "total_amount", "description", "amount",
  "student_id", "student_name", "code", "name", "score"]);

export function issueText(warning) {
  const path = warning?.field || "";
  const row = /^(items|subjects)\[(\d+)\](?:\.(\w+))?$/.exec(path);
  const label = row ? `${labels[row[1]]}, dòng ${Number(row[2]) + 1}${row[3] ? " · " + labels[row[3]] : ""}` : labels[path];
  const reason = {
    LOW_CONFIDENCE: "Độ tin cậy thấp, hãy đối chiếu bản gốc.",
    MISSING_REQUIRED_FIELD: "Thiếu thông tin bắt buộc.",
    MISSING_CONFIDENCE: "Không có điểm tin cậy.",
    INVALID_FIELD_VALUE: "Không đọc được giá trị hợp lệ.",
    HANDWRITTEN_DOCUMENT: "Hãy đối chiếu các trường viết tay.",
    TEXTRACT_PARTIAL_SUCCESS: "OCR chỉ đọc được một phần tài liệu.",
    INCOMPLETE_LINE_ITEM: "Thiếu mô tả hoặc thành tiền.",
  }[warning?.code] || warningText(warning);
  return label ? `${label} — ${reason}` : reason;
}

function element(tag, text, className) {
  const node = document.createElement(tag);
  if (text) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function button(text, action) {
  const control = element("button", text, "button button-secondary");
  control.type = "button";
  control.addEventListener("click", action);
  return control;
}

function inputs(fields, values, warnings, prefix = "") {
  const grid = element("div", "", "field-grid");
  for (const key of fields) {
    const label = element("label", labels[key] + (required.has(key) ? " *" : ""));
    const input = element("input");
    input.name = key;
    input.required = required.has(key);
    input.type = numeric.has(key) ? "number" : key === "invoice_date" ? "date" : "text";
    if (numeric.has(key)) {
      input.min = "0";
      input.step = "any";
      input.max = String(Number.MAX_SAFE_INTEGER);
    } else if (key === "currency") {
      input.pattern = "[A-Za-z]{3}";
      input.placeholder = "VND, USD, EUR…";
      input.maxLength = 3;
    } else input.maxLength = 512;
    input.value = values[key] ?? "";
    label.append(input);
    for (const warning of warnings.filter(w => w.field === prefix + key && w.severity !== "INFO")) {
      label.append(element("small", issueText(warning), "field-issue"));
      if (key === "invoice_date" && Array.isArray(warning.candidates)) {
        for (const date of warning.candidates) {
          label.append(button(date, () => { input.value = date; input.focus(); }));
        }
      }
    }
    grid.append(label);
  }
  return grid;
}

function readValues(grid) {
  return Object.fromEntries([...grid.querySelectorAll("input")].map(input => {
    let value = input.value.trim();
    if (input.name === "currency") value = value.toUpperCase();
    if (!value) value = null;
    else if (numeric.has(input.name)) value = input.valueAsNumber;
    return [input.name, value];
  }));
}

export function reviewEditor(doc, save, onError) {
  const invoice = doc.document_type === "INVOICE";
  const fields = invoice
    ? ["vendor_name", "invoice_number", "invoice_date", "currency", "subtotal", "tax_amount", "total_amount"]
    : ["student_id", "student_name", "school_name", "academic_year", "gpa"];
  const collection = invoice ? "items" : "subjects";
  const columns = invoice ? ["description", "quantity", "unit_price", "amount"] : ["code", "name", "credits", "score", "letter_grade"];
  const data = doc.confirmed || doc.extracted || {};
  const warnings = doc.confirmed ? [] : (doc.warnings || []);
  const form = element("form", "", "review-editor");
  const main = inputs(fields, data, warnings);
  const rows = element("div");
  function addRow(row, index) {
    const group = element("fieldset");
    group.append(element("legend", invoice ? "Dòng hàng" : "Môn học"),
      inputs(columns, row, warnings, `${collection}[${index}].`),
      button("Xóa dòng", () => group.remove()));
    rows.append(group);
  }
  (data[collection] || []).forEach(addRow);
  const errors = element("div", "", "review-errors");
  errors.setAttribute("role", "alert");
  const submit = element("button", "Lưu và xác nhận", "button button-primary");
  submit.type = "submit";
  const actions = element("div", "", "review-actions");
  actions.append(submit, button("Hủy", () => form.remove()));
  form.append(element("h3", "Đối chiếu và xác nhận"),
    element("p", "Các trường có dấu * là bắt buộc. Khi lưu, bạn xác nhận đã kiểm tra toàn bộ kết quả với bản gốc.", "result-message"),
    main, element("h3", labels[collection]), rows, button("+ Thêm dòng", () => addRow({}, -1)), errors, actions);
  form.addEventListener("submit", async event => {
    event.preventDefault();
    const result = readValues(main);
    result[collection] = [...rows.querySelectorAll(".field-grid")].map(readValues);
    if (!invoice && !result.subjects.length) {
      errors.textContent = "Cần ít nhất một môn học.";
      return;
    }
    submit.disabled = true;
    errors.replaceChildren();
    try {
      await save(result);
    } catch (error) {
      if (error.issues?.length) {
        for (const issue of error.issues) errors.append(element("p", issueText(issue)));
      } else errors.textContent = onError(error);
    } finally {
      submit.disabled = false;
    }
  });
  return form;
}
