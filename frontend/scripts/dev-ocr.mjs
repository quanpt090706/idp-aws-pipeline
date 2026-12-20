import { execFile, spawn } from "node:child_process";
import { existsSync, mkdirSync, realpathSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { setTimeout as delay } from "node:timers/promises";
import path from "node:path";
import { promisify } from "node:util";

const root = realpathSync(fileURLToPath(new URL("../../", import.meta.url)));
const data = path.join(root, ".local-ocr");
const backendPort = Number(process.env.OCR_BACKEND_PORT || 5174);
const tag = "idp-ocr-local:dev";
const readCommand = promisify(execFile);
const env = {
  ...process.env, OCR_BACKEND_PORT: String(backendPort),
  PADDLE_PDX_CACHE_HOME: "/tmp/idp-paddlex",
  PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK: "True", HF_HUB_OFFLINE: "1",
  OMP_NUM_THREADS: "2", OPENBLAS_NUM_THREADS: "1", MKL_NUM_THREADS: "2",
  PYTHONDONTWRITEBYTECODE: "1",
};
const children = [];

function start(command, args) {
  const child = spawn(command, args, { cwd: root, env, stdio: "inherit" });
  children.push(child);
  return new Promise((resolve, reject) => {
    child.once("error", reject);
    child.once("exit", (code, signal) => {
      if (code === 0 || signal === "SIGTERM") resolve();
      else reject(new Error(`${command} stopped (${code ?? signal})`));
    });
  });
}

function stop() {
  for (const child of children) child.kill("SIGTERM");
}
process.on("SIGINT", stop);
process.on("SIGTERM", stop);

try {
  const { stdout } = await readCommand("git", ["rev-parse", "HEAD"], { cwd: root });
  const commit = stdout.trim();
  env.OCR_COMMIT = commit;
  mkdirSync(data, { recursive: true });
  const healthUrl = `http://127.0.0.1:${backendPort}/health`;
  if (await fetch(healthUrl, { signal: AbortSignal.timeout(500) }).catch(() => null)) {
    throw new Error(`Port ${backendPort} already has an OCR backend or HTTP server.`);
  }
  let nativePython = process.env.OCR_PYTHON;
  if (!nativePython) {
    try {
      await readCommand("docker", ["info", "--format", "{{.ServerVersion}}"], { cwd: root });
    } catch (error) {
      const fallback = path.join(data, "venv", "bin", "python");
      if (!existsSync(fallback)) throw error;
      console.log("Docker is unavailable. Using the prepared Python runtime in .local-ocr/venv.");
      nativePython = fallback;
    }
  }
  let backend;
  if (nativePython) {
    backend = start(nativePython, ["-m", "scripts.local_ocr.server", "--port", String(backendPort)]);
  } else {
    await start("docker", ["build", "--platform", "linux/amd64", "--target", "local",
      "-f", "lambdas/vi_ocr/Dockerfile", "-t", tag, "."]);
    const inspect = await readCommand("docker", ["image", "inspect", "--format", "{{.Id}}", tag], { cwd: root });
    const image = inspect.stdout.trim();
    backend = start("docker", ["run", "--rm", "--init", "--platform", "linux/amd64",
      "--cpus", "2", "--memory", "3008m", "--read-only", "--tmpfs", "/tmp:rw,size=512m",
      "--publish", `127.0.0.1:${backendPort}:5174`, "--volume", `${data}:/var/task/.local-ocr`,
      "--env", `OCR_COMMIT=${commit}`, "--env", `OCR_RUNTIME=docker@${image}`,
      "--entrypoint", "python", tag, "-m", "scripts.local_ocr.server", "--host", "0.0.0.0"]);
  }
  const ready = async () => {
    for (let attempt = 0; attempt < 60; attempt += 1) {
      const response = await fetch(healthUrl, { signal: AbortSignal.timeout(500) }).catch(() => null);
      if (response?.ok) return;
      await delay(500, undefined, { ref: false });
    }
    throw new Error("OCR backend did not become ready.");
  };
  await Promise.race([ready(), backend.then(() => { throw new Error("OCR backend stopped."); })]);
  await Promise.race([backend, start(process.execPath, ["frontend/scripts/dev.mjs"])]);
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
} finally {
  stop();
}
