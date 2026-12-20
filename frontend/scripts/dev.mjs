import { createServer, request } from "node:http";
import { readFile } from "node:fs/promises";
import { fileURLToPath } from "node:url";
import path from "node:path";
import { configFromEnv } from "./config.mjs";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const ocrPort = process.env.OCR_BACKEND_PORT;
let webPort = Number(process.env.OCR_WEB_PORT || 5173);
const config = ocrPort ? { mode: "ocr", apiUrl: "/local-ocr" } : configFromEnv(process.env);
const mime = { ".html": "text/html", ".css": "text/css", ".js": "text/javascript", ".json": "application/json" };
const server = createServer(async (req, res) => {
  try {
    const pathname = new URL(req.url, "http://localhost").pathname;
    if (ocrPort && pathname.startsWith("/local-ocr/")) {
      const host = req.headers.host;
      const sameOrigin = !req.headers.origin || req.headers.origin === `http://${host}`;
      if (![`localhost:${webPort}`, `127.0.0.1:${webPort}`].includes(host) || !sameOrigin) {
        res.writeHead(403).end();
        return;
      }
      const upstream = request({
        hostname: "127.0.0.1", port: ocrPort, method: req.method,
        path: req.url.slice("/local-ocr".length), headers: req.headers,
      }, reply => {
        res.writeHead(reply.statusCode, reply.headers);
        reply.pipe(res);
      });
      upstream.on("error", () => {
        if (!res.headersSent) res.writeHead(502, { "Content-Type": "application/json" });
        res.end(JSON.stringify({ error: "LOCAL_OCR_UNAVAILABLE" }));
      });
      res.on("close", () => upstream.destroy());
      req.pipe(upstream);
      return;
    }
    if (pathname === "/config.json") {
      res.writeHead(200, { "Content-Type": "application/json", "Cache-Control": "no-store" });
      res.end(JSON.stringify(config));
      return;
    }
    const relative = pathname === "/" ? "index.html" : pathname.slice(1);
    if (!/^(index\.html|styles\.css|app\.js|auth\.js|api\.js|format\.js|review\.js|mock\.js|mock\/(invoice|transcript)\.json)$/.test(relative)) {
      res.writeHead(404);
      res.end();
      return;
    }
    const filename = relative.startsWith("mock/")
      ? path.join(root, "..", "tests", "fixtures", "expected", path.basename(relative))
      : path.join(root, "src", relative);
    const body = await readFile(filename);
    res.writeHead(200, { "Content-Type": mime[path.extname(filename)], "Cache-Control": "no-store" });
    res.end(body);
  } catch {
    res.writeHead(500);
    res.end();
  }
});
server.on("error", error => {
  if (error.code === "EADDRINUSE" && ocrPort && !process.env.OCR_WEB_PORT && webPort < 5183) {
    webPort += 1;
    server.listen(webPort, "127.0.0.1");
  } else {
    throw error;
  }
});
server.on("listening", () => console.log(`Frontend: http://localhost:${webPort}/`));
server.listen(webPort, "127.0.0.1");
