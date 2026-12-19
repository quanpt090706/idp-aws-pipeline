import { ApiError } from "./api.js";

const KEY = "idp-tv1-mock-documents";
const SAMPLE_ORIGINAL = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 360 180">
  <rect width="360" height="180" fill="#f3f6f1"/>
  <text x="180" y="95" text-anchor="middle" font-size="18" fill="#225e47">Tệp gốc minh họa</text>
</svg>`;

export class MockApi {
  constructor(storage, fetchImpl = globalThis.fetch.bind(globalThis)) {
    this.storage = storage;
    this.files = new Map();
    this.fetch = fetchImpl;
  }

  read() {
    try { return JSON.parse(this.storage.getItem(KEY) || "[]"); }
    catch { return []; }
  }

  save(documents) { this.storage.setItem(KEY, JSON.stringify(documents)); }

  async create(file, documentType, contentType, { language = "AUTO", date_order = "AUTO" } = {}) {
    const now = new Date().toISOString();
    const document = {
      document_id: crypto.randomUUID(), document_type: documentType,
      requested_language: language, requested_date_order: date_order,
      file_name: file.name, status: "UPLOAD_PENDING",
      created_at: now, updated_at: now,
    };
    this.save([document, ...this.read()]);
    return { document };
  }

  async upload(created, file) {
    const documents = this.read();
    const document = documents.find(doc => doc.document_id === created.document.document_id);
    if (file) this.files.set(document.document_id, URL.createObjectURL(file));
    document.status = "PROCESSING";
    document.ready_at = Date.now() + 2500;
    document.updated_at = new Date().toISOString();
    this.save(documents);
  }

  async list(cursor = null) {
    const documents = this.read();
    const offset = cursor ? Number(cursor) : 0;
    return {
      documents: documents.slice(offset, offset + 20),
      next_cursor: offset + 20 < documents.length ? String(offset + 20) : null,
    };
  }

  async original(id) {
    const url = this.files.get(id);
    if (url) return { url };
    if (!this.read().some(doc => doc.document_id === id)) throw new ApiError("NOT_FOUND", 404);
    this.sampleOriginalUrl ??= URL.createObjectURL(new Blob([SAMPLE_ORIGINAL], { type: "image/svg+xml" }));
    return { url: this.sampleOriginalUrl };
  }

  async confirm(id, version, confirmed) {
    const documents = this.read();
    const document = documents.find(doc => doc.document_id === id);
    if (!document || !["SUCCEEDED", "NEEDS_REVIEW"].includes(document.status)) {
      throw new ApiError("NOT_REVIEWABLE", 409);
    }
    if ((document.review_version || 0) !== version) throw new ApiError("STALE_REVIEW", 409);
    const now = new Date().toISOString();
    Object.assign(document, {
      confirmed, confirmed_by: "demo", confirmed_at: now, updated_at: now, review_version: version + 1,
    });
    this.save(documents);
    return { document };
  }

  async detail(id, signal) {
    const documents = this.read();
    const document = documents.find(doc => doc.document_id === id);
    if (!document) throw new ApiError("NOT_FOUND", 404);
    if (document.status === "PROCESSING" && Date.now() >= document.ready_at) {
      const fixture = document.document_type === "INVOICE" ? "invoice" : "transcript";
      const response = await this.fetch(`/mock/${fixture}.json`, { signal });
      if (!response.ok) throw new ApiError("API_ERROR", response.status);
      const result = await response.json();
      signal?.throwIfAborted();
      Object.assign(document, result, {
        status: result.warnings?.some(w => w.severity !== "INFO") || result.confidence < 80
          ? "NEEDS_REVIEW" : "SUCCEEDED",
        updated_at: new Date().toISOString(),
      });
      delete document.ready_at;
      this.save(documents);
    }
    return { document };
  }
}
