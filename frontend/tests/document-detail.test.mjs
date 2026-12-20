import assert from "node:assert/strict";
import { test } from "node:test";
import { documentMessage, elapsedText, formatNumber, nextPollDelay, previewKind, STATUS_LABELS, waitingStage } from "../src/format.js";
import { MockApi } from "../src/mock.js";

test("poll delays start at three seconds and cap at fifteen seconds", () => {
  let delay;
  for (const expected of [3000, 4500, 6750, 10125, 15000, 15000]) {
    delay = nextPollDelay(delay);
    assert.equal(delay, expected);
  }
});

test("waiting stages and elapsed time are displayed in Vietnamese", () => {
  assert.equal(waitingStage("UPLOAD_PENDING"), "Đang chờ tải tệp lên");
  assert.equal(waitingStage("QUEUED"), "Đã vào hàng chờ xử lý");
  assert.equal(waitingStage("PROCESSING"), "Đang nhận dạng nội dung (OCR)");
  assert.equal(waitingStage("SUCCEEDED"), "");
  assert.equal(elapsedText(-1000), "Đã chờ 0 phút 0 giây");
  assert.equal(elapsedText(123999), "Đã chờ 2 phút 3 giây");
});

test("document numbers preserve up to six fractional digits", () => {
  assert.equal(formatNumber(12.345678), "12,345678");
  assert.equal(formatNumber(0.000001), "0,000001");
});

test("preview kind matches the final supported file extension", () => {
  assert.equal(previewKind("report.PDF"), "pdf");
  for (const name of ["one.jpg", "two.JPEG", "three.png"]) assert.equal(previewKind(name), "image");
  for (const name of ["pdf", "report.pdf.exe", "report", null]) assert.equal(previewKind(name), null);
});

test("document messages explain the new rejection reasons", () => {
  for (const [reject_reason, message] of Object.entries({
    PDF_ENCRYPTED: "Tệp PDF có mật khẩu. Hãy gỡ mật khẩu rồi tải lên lại.",
    PDF_CORRUPT: "Tệp PDF bị hỏng hoặc không đọc được.",
    CONTENT_TYPE_MISMATCH: "Loại tệp khai báo không khớp với nội dung tệp.",
  })) assert.equal(documentMessage({ status: "REJECTED", reject_reason }), message);
});

function storage(entries = []) {
  const data = new Map(entries);
  return {
    getItem: key => data.get(key) ?? null,
    setItem: (key, value) => data.set(key, value),
    removeItem: key => data.delete(key),
  };
}

test("mock supplies an original both before and after a page reload", async () => {
  const session = storage();
  const api = new MockApi(session);
  const png = new Blob(["uploaded bytes"], { type: "image/png" });
  const created = await api.create({ name: "one.png" }, "INVOICE");
  const id = created.document.document_id;
  await api.upload(created, png);
  const { url: uploaded } = await api.original(id);
  const { url: fallback } = await new MockApi(session).original(id);
  try {
    assert.equal(await (await fetch(uploaded)).text(), "uploaded bytes");
    const sample = await fetch(fallback);
    assert.equal(sample.headers.get("Content-Type"), "image/svg+xml");
    assert.match(await sample.text(), /<svg/);
  } finally {
    URL.revokeObjectURL(uploaded);
    URL.revokeObjectURL(fallback);
  }
});

class Element {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.events = {};
    this.className = "";
    this.text = "";
    this.classList = {
      add: name => { this.className += ` ${name}`; },
      toggle: (name, enabled) => {
        const classes = this.className.split(" ").filter(part => part && part !== name);
        if (enabled) classes.push(name);
        this.className = classes.join(" ");
      },
    };
  }

  get isConnected() { return this.tag === "body" || Boolean(this.parent?.isConnected); }
  get textContent() { return this.text + this.children.map(child => child.textContent).join(" "); }
  set textContent(value) { this.replaceChildren(); this.text = value ?? ""; }
  setAttribute(name, value) { this[name] = value; }
  addEventListener(name, handler) { this.events[name] = handler; }
  click() { return this.events.click?.(); }
  scrollIntoView() {}

  append(...children) {
    for (const child of children) child.parent = this;
    this.children.push(...children);
  }

  prepend(child) {
    child.parent = this;
    this.children.unshift(child);
  }

  replaceChildren(...children) {
    for (const child of this.children) child.parent = null;
    this.children = [];
    this.text = "";
    this.append(...children);
  }

  find(match) {
    if (match(this)) return this;
    for (const child of this.children) {
      const found = child.find(match);
      if (found) return found;
    }
    return null;
  }

  querySelector(selector) {
    return this.find(child => child.className.split(" ").includes(selector.slice(1)));
  }
}

function fakeClock(t) {
  let now = Date.parse("2026-12-18T00:00:00Z");
  let nextId = 0;
  const timers = new Map();
  t.mock.method(Date, "now", () => now);
  t.mock.method(globalThis, "setTimeout", (callback, delay) => {
    const id = ++nextId;
    timers.set(id, { callback, time: now + delay });
    return id;
  });
  t.mock.method(globalThis, "clearTimeout", id => timers.delete(id));
  return {
    count: () => timers.size,
    async tick() {
      const [id, { callback, time }] = [...timers].sort(([, a], [, b]) => a.time - b.time)[0];
      const elapsed = time - now;
      now = time;
      timers.delete(id);
      await callback();
      return elapsed;
    },
  };
}

let appId = 0;
async function openApp(t, docs, detail, original, mode = "live") {
  const clock = fakeClock(t);
  const body = new Element("body");
  const elements = new Map();
  const byId = id => {
    if (!elements.has(id)) {
      const element = new Element("div");
      elements.set(id, element);
      body.append(element);
    }
    return elements.get(id);
  };
  const payload = Buffer.from(JSON.stringify({ exp: Date.now() / 1000 + 3600 })).toString("base64url");
  const globals = {
    document: { getElementById: byId, createElement: tag => new Element(tag) },
    window: {},
    location: { origin: "https://site.example.test", search: "", assign() {} },
    history: {},
    sessionStorage: storage([["idp-tv1-token", `header.${payload}.signature`]]),
  };
  for (const [key, value] of Object.entries(globals)) {
    const previous = Object.getOwnPropertyDescriptor(globalThis, key);
    Object.defineProperty(globalThis, key, { configurable: true, value });
    t.after(() => previous ? Object.defineProperty(globalThis, key, previous) : delete globalThis[key]);
  }
  t.mock.method(globalThis, "fetch", async (url, options) => {
    if (url === "/config.json") return Response.json(mode === "ocr" ? {
      mode, apiUrl: "/local-ocr",
    } : {
      mode: "live", apiUrl: "https://api.example.test", cognitoDomain: "https://login.example.test", clientId: "abc123",
    });
    if (mode === "ocr") assert.equal(options.headers.Authorization, undefined);
    const path = new URL(url, "http://localhost").pathname.replace(/^\/local-ocr/, "");
    const [, , id, action] = path.split("/");
    if (!id) return Response.json({ documents: docs });
    if (action === "original") return Response.json({ url: original(id) });
    return detail(id, options.signal);
  });
  await import(`../src/app.js?test=${++appId}`);
  return {
    byId,
    clock,
    content: byId("result-content"),
    select: index => byId("documents-list").children[index].children[0].click(),
  };
}

const detailResponse = (doc, status = doc.status) => Response.json({ document: { ...doc, status } });
const apiError = status => Response.json({ error: "API_ERROR" }, { status });

test("local OCR opens without Cognito and explains a Textract cache miss", async t => {
  const doc = {
    document_id: "a", file_name: "transcript.jpg", status: "FAILED",
    ocr_engine: "TEXTRACT", measurement: "TEXTRACT_UNMEASURED",
    error_code: "TEXTRACT_CACHE_MISS", ocr_timing: { elapsed_ms: 17 },
  };
  const { select, content, byId } = await openApp(t, [doc], () => detailResponse(doc), undefined, "ocr");
  await select(0);
  assert.match(content.textContent, /Nguồn đọc Textract Thời gian local 17 ms/);
  assert.match(content.textContent, /Chưa có kết quả Textract cho tệp này/);
  assert.equal(byId("logout-button").hidden, true);
});

test("local OCR shows the page, reason and amounts from both reads", async t => {
  const doc = {
    document_id: "a", document_type: "INVOICE", file_name: "invoice.pdf", status: "NEEDS_REVIEW",
    ocr_engine: "PDF_TEXT", ocr_source: "PDF local", ocr_timing: { elapsed_ms: 37 },
    extracted: { total_amount: 275, currency: "USD" },
    verification: { records: [{
      field: "total_amount", page: 2, reason: "Có nhiều số cạnh nhãn tổng.",
      before: 275, reread: 225, reread_source: "TESSERACT", attempted: true, regions: [[0.1,0.7,1,0.9]],
    }] },
  };
  const { select, content } = await openApp(t, [doc], () => detailResponse(doc), undefined, "ocr");
  await select(0);
  assert.match(content.textContent, /Nguồn đọc PDF local/);
  assert.match(content.textContent, /Trang 2 · Tổng tiền/);
  assert.match(content.textContent, /Có nhiều số cạnh nhãn tổng/);
  assert.match(content.textContent, /Lượt đầu 275/);
  assert.match(content.textContent, /Đọc lại · Tesseract 225/);
});

test("polling retries 503, 429 and network errors, updates waiting text and stops on success", async t => {
  const doc = { document_id: "a", file_name: "invoice.pdf", created_at: "2026-12-17T23:59:00Z" };
  const replies = [
    () => detailResponse(doc, "QUEUED"),
    () => apiError(503),
    () => detailResponse(doc, "PROCESSING"),
    () => apiError(429),
    () => { throw new TypeError("Failed to fetch"); },
    () => detailResponse(doc, "SUCCEEDED"),
  ];
  const { select, clock, content } = await openApp(t, [doc], () => replies.shift()());
  await select(0);
  assert.match(content.textContent, /Đã vào hàng chờ xử lý Đã chờ 1 phút 0 giây/);
  assert.doesNotMatch(content.textContent, /Lần xử lý đầu tiên/);
  assert.equal(await clock.tick(), 3000);
  assert.match(content.textContent, /Đã vào hàng chờ xử lý Đã chờ 1 phút 3 giây Lần xử lý đầu tiên có thể mất vài phút\./);
  assert.equal(await clock.tick(), 4500);
  assert.match(content.textContent, /Đang nhận dạng nội dung \(OCR\) Đã chờ 1 phút 7 giây/);
  for (const delay of [6750, 10125, 15000]) assert.equal(await clock.tick(), delay);
  assert.match(content.textContent, /Kết quả tự động/);
  assert.doesNotMatch(content.textContent, /Đã chờ/);
  assert.equal(clock.count(), 0);
});

test("an older list response does not undo the terminal document status", async t => {
  const doc = { document_id: "a", file_name: "invoice.pdf", status: "PROCESSING" };
  const { select, byId } = await openApp(t, [doc], () => detailResponse(doc, "SUCCEEDED"));
  await select(0);
  const list = byId("documents-list").textContent;
  assert.match(list, new RegExp(STATUS_LABELS.SUCCEEDED));
  assert.doesNotMatch(list, new RegExp(STATUS_LABELS.PROCESSING));
});

test("polling stops on 404 and retries via the inline button", async t => {
  const doc = { document_id: "a", file_name: "invoice.pdf" };
  const replies = [detailResponse(doc, "UPLOAD_PENDING"), apiError(404), detailResponse(doc, "REJECTED")];
  const { select, clock, content } = await openApp(t, [doc], () => replies.shift());
  await select(0);
  assert.match(content.textContent, /Đang chờ tải tệp lên Đã chờ 0 phút 0 giây/);
  await clock.tick();
  assert.match(content.textContent, /Không tìm thấy tài liệu/);
  assert.equal(clock.count(), 0);
  await content.find(element => element.textContent === "Thử lại").click();
  assert.match(content.textContent, /Tệp không được chấp nhận/);
  assert.equal(clock.count(), 0);
});

test("polling pauses at twenty minutes and cancels an in-flight request", async t => {
  const doc = { document_id: "a" };
  let signal;
  const { select, clock, byId, content } = await openApp(t, [doc], (_id, requestSignal) => {
    if (!signal) {
      signal = requestSignal;
      return detailResponse(doc, "PROCESSING");
    }
    return new Promise((_, reject) => signal.addEventListener("abort", () => reject(signal.reason)));
  });
  await select(0);
  const polling = clock.tick();
  assert.equal(await clock.tick(), 20 * 60 * 1000 - 3000);
  await polling;
  assert.equal(signal.aborted, true);
  assert.match(byId("notice").textContent, /Đã tạm dừng tự cập nhật/);
  assert.match(content.textContent, /Đã chờ 20 phút 0 giây/);
  assert.equal(clock.count(), 0);
});

test("selecting another document detaches the editor and preview before a 403 reply", async t => {
  const invoice = { document_id: "a", file_name: "invoice.pdf", document_type: "INVOICE", status: "SUCCEEDED" };
  const image = { ...invoice, document_id: "b", file_name: "receipt.PNG" };
  const s3 = "https://files.s3.ap-southeast-1.amazonaws.com";
  const originalCalls = [];
  let finishSelection;
  const { select, clock, content } = await openApp(t, [invoice, image], id => {
    if (id === "a") return detailResponse(invoice);
    if (finishSelection) return detailResponse(image);
    return new Promise(resolve => { finishSelection = resolve; });
  }, id => {
    originalCalls.push(id);
    return `${s3}/${id}/${originalCalls.length}`;
  });
  const button = text => content.find(element => element.tag === "button" && element.textContent === text);
  await select(0);
  assert.deepEqual(originalCalls, []);
  button("Kiểm tra và xác nhận").click();
  const editor = content.querySelector(".review-editor");
  const vendor = editor.find(element => element.name === "vendor_name");
  vendor.value = "Đang chỉnh sửa";
  await new Promise(resolve => setImmediate(resolve));
  const pdf = content.find(element => element.tag === "iframe");
  assert.equal(pdf.title, "Bản gốc");
  assert.equal(pdf.referrerpolicy, "no-referrer");
  assert.equal(pdf.src, `${s3}/a/1`);
  await button("Tải lại bản gốc").click();
  assert.equal(content.find(element => element.tag === "iframe").src, `${s3}/a/2`);
  assert.equal(content.querySelector(".review-editor"), editor);
  assert.equal(vendor.value, "Đang chỉnh sửa");

  const pending = select(1);
  assert.equal(content.textContent, "Đang tải tài liệu…");
  assert.equal(editor.isConnected, false);
  assert.equal(content.querySelector(".review-preview"), null);
  finishSelection(apiError(403));
  await pending;
  assert.match(content.textContent, /Bạn không có quyền truy cập tài liệu này/);
  assert.equal(clock.count(), 0);
  await button("Thử lại").click();
  await button("Xem bản gốc bên cạnh").click();
  const img = content.find(element => element.tag === "img");
  assert.equal(img.alt, "Bản gốc");
  assert.equal(img.referrerpolicy, "no-referrer");
  assert.equal(img.src, `${s3}/b/3`);
  assert.equal(content.querySelector(".review-editor"), null);
});

test("unsafe originals never become preview sources or new-tab destinations", async t => {
  const invoice = { document_id: "a", file_name: "invoice.pdf", document_type: "INVOICE", status: "SUCCEEDED" };
  const image = { ...invoice, document_id: "b", file_name: "receipt.png" };
  const docs = [invoice, image];
  const errorMessage = "Không mở được bản gốc an toàn. Hãy thử lại.";
  const signedUrl = "https://files.s3.ap-southeast-1.amazonaws.com/invoice.pdf";
  let url = "https://amazonaws.com.evil.com/original";
  const { select, byId, content } = await openApp(t, docs, id => detailResponse(docs.find(doc => doc.document_id === id)), () => url);
  const button = text => content.find(element => element.tag === "button" && element.textContent === text);
  const previewSources = [];
  const createElement = document.createElement;
  t.mock.method(document, "createElement", tag => {
    const element = createElement(tag);
    if (tag === "iframe" || tag === "img") {
      Object.defineProperty(element, "src", { set: value => previewSources.push(value) });
    }
    return element;
  });
  const tabs = [];
  window.open = (target, name) => {
    assert.equal(target, "about:blank");
    assert.equal(name, "_blank");
    const tab = {
      opener: window,
      destinations: [],
      location: { replace(destination) { tab.destinations.push(destination); } },
      close() { tab.closed = true; },
      closed: false,
    };
    tabs.push(tab);
    return tab;
  };

  for (const index of [0, 1]) {
    await select(index);
    await button("Xem bản gốc bên cạnh").click();
    const media = content.querySelector(".review-preview-media");
    assert.equal(media.textContent, errorMessage);
    assert.equal(media.find(element => element.tag === "iframe" || element.tag === "img"), null);
  }
  assert.deepEqual(previewSources, []);
  await button("Xem bản gốc ↗").click();
  assert.equal(byId("notice").textContent, errorMessage);
  assert.equal(tabs[0].closed, true);
  assert.equal(tabs[0].opener, null);
  assert.deepEqual(tabs[0].destinations, []);

  url = signedUrl;
  await button("Xem bản gốc ↗").click();
  assert.equal(tabs[1].closed, false);
  assert.equal(tabs[1].opener, null);
  assert.deepEqual(tabs[1].destinations, [signedUrl]);
});

test("changing selection and logging out cancel polling", async t => {
  const docs = [{ document_id: "a" }, { document_id: "b" }];
  const signals = [];
  const { select, clock, byId } = await openApp(t, docs, (id, signal) => {
    signals.push(signal);
    return detailResponse({ document_id: id }, "PROCESSING");
  });
  await select(0);
  await select(1);
  assert.equal(signals[0].aborted, true);
  assert.equal(clock.count(), 2);
  byId("logout-button").click();
  assert.equal(signals[1].aborted, true);
  assert.equal(clock.count(), 0);
});

test("401 follows the session error path and stops polling", async t => {
  const doc = { document_id: "a" };
  const replies = [detailResponse(doc, "QUEUED"), Response.json({ error: "UNAUTHORIZED" }, { status: 401 })];
  const { select, clock, byId, content } = await openApp(t, [doc], () => replies.shift());
  await select(0);
  await clock.tick();
  assert.equal(clock.count(), 0);
  assert.equal(byId("workspace").hidden, true);
  assert.equal(byId("login-panel").hidden, false);
  assert.match(byId("notice").textContent, /Phiên đăng nhập không hợp lệ/);
  assert.equal(content.children.length, 0);
  assert.equal(sessionStorage.getItem("idp-tv1-token"), null);
});
