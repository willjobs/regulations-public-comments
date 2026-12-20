// Headless compatibility spike with a loopback server and a dedicated Chromium worker.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createReadStream, existsSync, readFileSync, statSync} from "node:fs";
import {createServer} from "node:http";
import {basename, dirname, join, resolve} from "node:path";
import {pathToFileURL, fileURLToPath} from "node:url";

const [scratchArgument, wheelArgument, modelArgument] = process.argv.slice(2);
assert(wheelArgument && scratchArgument, "Usage: node run.mjs SCRATCH WHEEL [MODEL_DIR]");
const scratch = resolve(scratchArgument);
const wheel = resolve(wheelArgument);
const model = modelArgument && resolve(modelArgument);
const root = resolve(dirname(fileURLToPath(import.meta.url)), "../..");
const modules = join(scratch, "node_modules");
const runtime = join(modules, "pyodide");
const lock = JSON.parse(readFileSync(join(runtime, "pyodide-lock.json"), "utf8"));
const assets = new Map();
const browserFile = process.env.CHROMIUM || "/usr/bin/chromium";

function download(url, file) {
  if (!existsSync(file)) {
    execFileSync("curl", ["-fsSL", "--retry", "2", url, "-o", file], {stdio: "inherit"});
  }
}

function addPackage(name) {
  const entry = lock.packages[name];
  const url = "/pyodide/" + entry.file_name;
  if (assets.has(url)) return;
  const file = join(scratch, entry.file_name);
  download("https://cdn.jsdelivr.net/pyodide/v0.28.3/full/" + entry.file_name, file);
  assets.set(url, file);
  entry.depends.forEach(addPackage);
}

for (const name of ["sqlite3", "numpy", "scikit-learn", "micropip", "requests", "tzdata"]) {
  addPackage(name);
}

const requestsMetadata = JSON.parse(execFileSync("curl", [
  "-fsSL", "https://pypi.org/pypi/requests/2.32.5/json",
]));
const requestsAsset = requestsMetadata.urls.find(entry => entry.filename.endsWith(".whl"));
download(requestsAsset.url, join(scratch, requestsAsset.filename));
assets.set("/wheel/" + requestsAsset.filename, join(scratch, requestsAsset.filename));
assets.set("/wheel/" + basename(wheel), wheel);
for (const name of [
  "pyodide.mjs", "pyodide.asm.js", "pyodide.asm.wasm", "pyodide-lock.json", "python_stdlib.zip",
]) {
  assets.set("/pyodide/" + name, join(runtime, name));
}
assets.set("/worker.mjs", join(root, "scripts/analytics_spike/worker.mjs"));
assets.set("/umap/umap-js.js", join(modules, "umap-js/lib/umap-js.js"));
assets.set("/benchmark.py", join(root, "scripts/benchmark_analytics.py"));
assets.set("/example.py", join(root, "scripts/analytics_example.py"));
assets.set("/fixture.json", join(root, "examples/analytics/synthetic.json"));
if (model) {
  for (const name of ["config.json", "tokenizer.json", "tokenizer_config.json", "onnx/model_quantized.onnx"]) {
    assets.set("/model/minilm/" + name, join(model, name));
  }
  for (const name of ["transformers.js", "ort-wasm-simd-threaded.jsep.mjs", "ort-wasm-simd-threaded.jsep.wasm"]) {
    assets.set("/transformers/" + name, join(modules, "@huggingface/transformers/dist", name));
  }
}

const server = createServer((request, response) => {
  if (request.url === "/favicon.ico") {
    response.writeHead(204).end();
    return;
  }
  if (request.url === "/") {
    response.writeHead(200, {"Content-Type": "text/html"});
    response.end("<!DOCTYPE html><title>Analytics compatibility spike</title>");
    return;
  }
  const path = new URL(request.url, "http://localhost").pathname;
  const file = assets.get(path);
  if (!file || !existsSync(file)) {
    response.writeHead(404).end();
    return;
  }
  const mime = /\.[cm]?js$/.test(path) ? "application/javascript"
    : path.endsWith(".wasm") ? "application/wasm"
    : path.endsWith(".json") ? "application/json" : "application/octet-stream";
  response.writeHead(200, {"Content-Type": mime, "Content-Length": statSync(file).size});
  createReadStream(file).pipe(response);
});

const {chromium} = await import(pathToFileURL(join(modules, "playwright-core/index.mjs")));
await new Promise(accept => server.listen(0, "127.0.0.1", accept));
let browser;
try {
  browser = await chromium.launch({executablePath: browserFile});
  const page = await browser.newPage();
  page.on("console", message => console.error(message.text()));
  page.on("requestfailed", request => console.error(request.url(), request.failure()));
  page.on("pageerror", error => console.error(error));
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  const results = await page.evaluate(data => new Promise((accept, reject) => {
    const timeout = setTimeout(() => reject(new Error("Worker timed out")), 120000);
    const worker = new Worker("/worker.mjs");
    const output = {};
    worker.onmessage = ({data}) => {
      if (data.phase === "error" || data.phase === "done") {
        clearTimeout(timeout);
        worker.terminate();
        if (data.error) reject(new Error(data.error));
        else accept(output);
      } else {
        output[data.phase] = data;
      }
    };
    worker.onerror = error => reject(new Error(error.message));
    worker.postMessage(data);
  }), {
    wheel: basename(wheel), requestsWheel: requestsAsset.filename, inference: Boolean(model), benchmark: process.env.ANALYTICS_SPIKE_BENCHMARK === "1",
    inferenceTexts: JSON.parse(readFileSync(assets.get("/fixture.json"), "utf8")).inference_texts,
  });
  assert.equal(results.analytics.crossOriginIsolated, false);
  assert.equal(results.umap.points.length, results.analytics.workflow.analysis.projection.points.length);
  assert(results.umap.points.every(point => Number.isFinite(point.x) && Number.isFinite(point.y)));
  results.chromium = browser.version();
  console.log(JSON.stringify(results, null, 2));
} finally {
  await browser?.close();
  server.close();
}
