export class ApiError extends Error {
  constructor(code, status, issues = []) {
    super(code);
    this.code = code;
    this.status = status;
    this.issues = issues;
  }
}

export class DocumentApi {
  constructor(baseUrl, getToken, fetchImpl = globalThis.fetch.bind(globalThis)) {
    this.baseUrl = baseUrl.replace(/\/$/, "");
    this.getToken = getToken;
    this.fetch = fetchImpl;
  }

  async request(method, path, body, signal) {
    const token = this.getToken?.();
    if (!token && this.getToken) throw new ApiError("SESSION_EXPIRED", 401);
    const response = await this.fetch(`${this.baseUrl}${path}`, {
      method,
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(body ? { "Content-Type": "application/json" } : {}),
      },
      ...(body ? { body: JSON.stringify(body) } : {}),
      ...(signal ? { signal } : {}),
    });
    let data;
    try { data = await response.json(); } catch { data = {}; }
    if (!response.ok) throw new ApiError(data.error || "API_ERROR", response.status, data.issues);
    return data;
  }

  async create(file, documentType, contentType, { language, date_order } = {}) {
    return this.request("POST", "/documents", {
      file_name: file.name, document_type: documentType, content_type: contentType,
      language, date_order,
    });
  }

  async upload(created, file) {
    const response = await this.fetch(created.upload_url, {
      method: "PUT", headers: created.upload_headers, body: file,
    });
    if (!response.ok) throw new ApiError("UPLOAD_FAILED", response.status);
  }

  async list(cursor = null) {
    const query = new URLSearchParams({ limit: "20" });
    if (cursor) query.set("cursor", cursor);
    return this.request("GET", `/documents?${query}`);
  }

  original(id) {
    return this.request("GET", `/documents/${encodeURIComponent(id)}/original`);
  }

  confirm(id, version, confirmed) {
    return this.request("POST", `/documents/${encodeURIComponent(id)}/confirm`, {
      review_version: version, confirmed,
    });
  }

  async detail(id, signal) {
    return this.request("GET", `/documents/${encodeURIComponent(id)}`, undefined, signal);
  }
}
