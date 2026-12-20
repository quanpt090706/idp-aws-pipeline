"""Loopback document API for OCR development."""

import argparse
import io
import json
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib import import_module
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from lambdas.parse.parsers.review import validate_confirmation
from lambdas.validate.rules import detect_format

from .layout import Document
from .pipeline import MAX_BYTES, process_document, versions
from .verification import preview

api = import_module("lambdas.document-api.handler")


class LocalOcrServer(ThreadingHTTPServer):
    def __init__(self, address):
        super().__init__(address, Handler)
        self.lock = Lock()
        self.documents = {}
        self.files = {}
        self.worker = ThreadPoolExecutor(max_workers=1)
        self.version = versions()
        self.evidence = Path(".local-ocr/evidence")
        self.evidence.mkdir(parents=True, exist_ok=True)

    def process(self, doc, content, content_type):
        result, raw = process_document(
            content, doc["file_name"], doc["document_type"], content_type,
            doc["requested_language"], doc["requested_date_order"],
        )
        identifier = doc["document_id"]
        if raw is not None:
            path = self.evidence / (identifier + ".json")
            try:
                path.write_text(api._response(200, raw)["body"], encoding="utf-8")
            except OSError as error:
                print(f"Could not save OCR evidence for {identifier}: {error}", flush=True)
        with self.lock:
            self.documents[identifier].update(result, updated_at=api._utc_now(), ocr_version=self.version)


class Handler(BaseHTTPRequestHandler):
    def send(self, status, body, content_type="application/json"):
        if content_type == "application/json":
            body = api._response(status, body)["body"].encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def dispatch(self):
        try:
            self.route()
        except api.RequestError as error:
            self.send(error.status, {"error": error.code})

    do_GET = do_POST = do_PUT = dispatch

    def body(self, limit):
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if not 0 <= length <= limit:
            raise api.RequestError(413, "INVALID_BODY")
        data = self.rfile.read(length)
        if len(data) != length:
            raise api.RequestError(400, "INVALID_BODY")
        return data

    def json_body(self, limit=8192):
        return api._body({"body": self.body(limit).decode("utf-8", errors="replace")}, limit)

    def route(self):
        url = urlsplit(self.path)
        method = self.command
        if method == "GET" and url.path == "/health":
            self.send(200, {"version": self.server.version})
        elif url.path == "/documents" and method == "GET":
            self.list_documents(parse_qs(url.query))
        elif url.path == "/documents" and method == "POST":
            self.create_document()
        else:
            self.document_route(method, url.path.split("/")[1:])

    def list_documents(self, query):
        cursor = query.get("cursor", [None])[0]
        with self.server.lock:
            ids = list(reversed(self.server.documents))
            if cursor is not None and cursor not in self.server.documents:
                raise api.RequestError(400, "INVALID_CURSOR")
            start = ids.index(cursor) + 1 if cursor else 0
            items = [api._public(self.server.documents[identifier]) for identifier in ids[start:start + 20]]
            next_cursor = items[-1]["document_id"] if start + len(items) < len(ids) else None
        self.send(200, {"documents": items, "next_cursor": next_cursor})

    def create_document(self):
        name, kind, content_type, language, order = api._upload_input(self.json_body())
        identifier = str(uuid4())
        now = api._utc_now()
        doc = {
            "document_id": identifier, "file_name": name, "document_type": kind,
            "requested_language": language, "requested_date_order": order, "status": "UPLOAD_PENDING",
            "created_at": now, "updated_at": now,
        }
        with self.server.lock:
            self.server.documents[identifier] = doc
        self.send(201, {
            "document": doc, "upload_url": f"/local-ocr/documents/{identifier}/file",
            "upload_method": "PUT", "upload_headers": {"Content-Type": content_type, "If-None-Match": "*"},
        })

    def document_route(self, method, segments):
        if len(segments) not in (2, 3, 4) or segments[0] != "documents":
            raise api.RequestError(404, "NOT_FOUND")
        identifier = segments[1]
        action = segments[2] if len(segments) >= 3 else ""
        with self.server.lock:
            stored = self.server.documents.get(identifier)
            if stored is None:
                raise api.RequestError(404, "NOT_FOUND")
            doc = stored.copy()

        if len(segments) == 4:
            if method != "GET" or action != "verification":
                raise api.RequestError(404, "NOT_FOUND")
            self.evidence_preview(doc, segments[3])
        elif (method, action) == ("GET", ""):
            self.send(200, {"document": doc})
        elif (method, action) == ("PUT", "file"):
            self.upload(doc)
        elif (method, action) == ("GET", "original") and identifier in self.server.files:
            self.send(200, {"url": f"/local-ocr/documents/{identifier}/file"})
        elif (method, action) == ("GET", "file") and identifier in self.server.files:
            content, content_type = self.server.files[identifier]
            self.send(200, content, content_type)
        elif (method, action) == ("POST", "confirm"):
            self.confirm(identifier)
        else:
            raise api.RequestError(404, "NOT_FOUND")

    def evidence_preview(self, doc, name):
        index = name.removesuffix(".png")
        records = doc.get("verification", {}).get("records", [])
        file_data = self.server.files.get(doc["document_id"])
        if (not file_data or not name.endswith(".png") or not index.isascii()
                or not index.isdecimal() or len(index) > 5 or int(index) >= len(records)):
            raise api.RequestError(404, "NOT_FOUND")
        with Document(*file_data) as source:
            image = preview(source, records[int(index)])
        stream = io.BytesIO()
        image.save(stream, format="PNG")
        self.send(200, stream.getvalue(), "image/png")

    def upload(self, doc):
        content = self.body(MAX_BYTES)
        content_type = self.headers.get("Content-Type")
        identifier = doc["document_id"]
        with self.server.lock:
            current = self.server.documents[identifier]
            if current["status"] != "UPLOAD_PENDING":
                raise api.RequestError(412, "UPLOAD_EXISTS")
            current.update(status="PROCESSING", updated_at=api._utc_now())
            expected = api.CONTENT_TYPES[Path(doc["file_name"]).suffix.lower()]
            # Preview only files whose declared and detected types agree.
            if expected == content_type == detect_format(content):
                self.server.files[identifier] = content, content_type
            self.server.worker.submit(self.server.process, doc, content, content_type)
        self.send(202, {"status": "PROCESSING"})

    def confirm(self, identifier):
        body = self.json_body(256_000)
        version = body.get("review_version")
        if set(body) != {"review_version", "confirmed"} or type(version) is not int or version < 0:
            raise api.RequestError(400, "INVALID_INPUT")
        with self.server.lock:
            doc = self.server.documents[identifier]
            if doc["status"] not in ("SUCCEEDED", "NEEDS_REVIEW"):
                raise api.RequestError(409, "NOT_REVIEWABLE")
            if version != doc.get("review_version", 0):
                raise api.RequestError(409, "STALE_REVIEW")
            data = body["confirmed"]
            issues = validate_confirmation(doc["document_type"], data)
            if issues:
                response, status = {"error": "INVALID_CONFIRMATION", "issues": issues[:30]}, 400
            else:
                encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                if len(encoded.encode()) > 150_000:
                    raise api.RequestError(413, "REVIEW_TOO_LARGE")
                now = api._utc_now()
                doc.update(confirmed=data, review_version=version + 1, confirmed_at=now, updated_at=now)
                response, status = {"document": doc.copy()}, 200
        self.send(status, response)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=5174)
    args = parser.parse_args()
    with LocalOcrServer((args.host, args.port)) as server:
        print(f"OCR backend listening on {args.host}:{args.port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
