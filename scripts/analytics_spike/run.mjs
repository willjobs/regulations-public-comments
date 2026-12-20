// Headless compatibility spike with a loopback server and a dedicated Chromium worker.
import assert from "node:assert/strict";
import {execFileSync} from "node:child_process";
import {createReadStream, existsSync, readFileSync, statSync} from "node:fs";
import {availableParallelism, platform, release, totalmem} from "node:os";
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
const configFile = process.env.ANALYTICS_SPIKE_WORKLOADS;
const workloadDefaults = {
  duplicate_fraction: 0, passages: 1, documents: 100, seed: 42, dimensions: 384,
  queries: 21, fit_records: 500, dense_bucket_budget: 100000, max_matrix_mib: 512,
};
function readWorkloads(filename) {
  const decoded = JSON.parse(readFileSync(filename, "utf8"));
  assert(Array.isArray(decoded) && decoded.length, "Expected a non-empty array of workloads");
  const names = new Set();
  return decoded.map(input => {
    const value = {...workloadDefaults, ...input};
    assert(typeof value.name === "string" && value.name && !names.has(value.name), "Workloads need unique names");
    names.add(value.name);
    for (const key of ["records", "passages", "documents", "seed", "dimensions", "queries",
        "fit_records", "dense_bucket_budget", "max_matrix_mib"]) {
      assert(Number.isSafeInteger(value[key]) && value[key] > 0, `Invalid workload ${key}`);
    }
    assert(value.documents >= 100, "At least 100 documents are needed for the 1% selection");
    assert(Number.isFinite(value.duplicate_fraction) && value.duplicate_fraction >= 0 &&
      value.duplicate_fraction < 1, "duplicate_fraction must be in [0, 1)");
    return value;
  });
}
const workloads = configFile ? readWorkloads(configFile) : null;
const workloadTimeout = Number(process.env.ANALYTICS_SPIKE_TIMEOUT_MS || 240000);
assert(Number.isSafeInteger(workloadTimeout) && workloadTimeout > 0, "Invalid workload timeout");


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

const requestsFilename = "requests-2.32.5-py3-none-any.whl";
if (!existsSync(join(scratch, requestsFilename))) {
  const requestsMetadata = JSON.parse(execFileSync("curl", [
    "-fsSL", "https://pypi.org/pypi/requests/2.32.5/json",
  ]));
  const requestsAsset = requestsMetadata.urls.find(entry => entry.filename === requestsFilename);
  download(requestsAsset.url, join(scratch, requestsFilename));
}
assets.set("/wheel/" + requestsFilename, join(scratch, requestsFilename));
assets.set("/wheel/" + basename(wheel), wheel);
for (const name of [
  "pyodide.mjs", "pyodide.asm.js", "pyodide.asm.wasm", "pyodide-lock.json", "python_stdlib.zip",
]) {
  assets.set("/pyodide/" + name, join(runtime, name));
}
assets.set("/worker.mjs", join(root, "scripts/analytics_spike/worker.mjs"));
for (const file of ["minilm.mjs", "session-check.mjs", "session-cache.mjs", "session-client.mjs", "session-worker.mjs", "session.py"]) {
  assets.set("/" + file, join(root, "scripts/analytics_spike", file));
}
assets.set("/umap/umap-js.js", join(modules, "umap-js/lib/umap-js.js"));
assets.set("/performance.py", join(root, "scripts/analytics_spike/performance.py"));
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
await new Promise((accept, reject) => {
  server.once("error", reject);
  server.listen(0, "127.0.0.1", accept);
});
async function runWorker(page, workerData) {
  await page.goto(`http://127.0.0.1:${server.address().port}`);
  return page.evaluate(data => new Promise((accept, reject) => {
    const worker = new Worker("/worker.mjs");
    const output = {};
    const longTasks = [];
    const initialJsHeap = performance.memory?.usedJSHeapSize ?? null;
    const observer = new PerformanceObserver(entries => {
      for (const entry of entries.getEntries()) longTasks.push(entry.duration);
    });
    observer.observe({type: "longtask", buffered: true});
    function finish(error) {
      clearTimeout(timeout);
      for (const entry of observer.takeRecords()) longTasks.push(entry.duration);
      observer.disconnect();
      worker.terminate();
      if (error) reject(new Error(error));
      else accept({
        ...output,
        main_thread_long_tasks_ms: longTasks,
        main_thread_js_heap_bytes: {
          before: initialJsHeap,
          after: performance.memory?.usedJSHeapSize ?? null,
        },
      });
    }
    const timeout = setTimeout(() => finish("Worker timed out"), data.timeout);
    worker.onmessage = ({data}) => {
      if (data.phase === "error" || data.phase === "done") {
        finish(data.error);
      } else if (data.phase === "transfer") {
        worker.postMessage({phase: "transfer_ack", kind: data.kind, receivedAt: performance.timeOrigin + performance.now()});
      } else {
        output[data.phase] = data;
      }
    };
    worker.onerror = error => finish(error.message || "Worker failed");
    worker.postMessage(data);
  }), workerData);
}

async function peakRendererRss(client, run) {
  let peak = null;
  let reading;
  const timer = setInterval(() => {
    if (reading) return;
    reading = client.send("SystemInfo.getProcessInfo").then(({processInfo}) => {
      let resident = 0;
      for (const {id, type} of processInfo) {
        if (type !== "renderer") continue;
        try {
          const match = /^VmRSS:\s+(\d+)/m.exec(readFileSync(`/proc/${id}/status`, "utf8"));
          if (match) resident += Number(match[1]) * 1024;
        } catch (error) {
          if (!["ENOENT", "EACCES", "EPERM"].includes(error.code)) throw error;
        }
      }
      if (resident) peak = Math.max(peak ?? 0, resident);
    }).catch(() => {}).finally(() => { reading = null; });
  }, 100);
  try {
    const results = await run();
    return {...results, sampled_peak_renderer_rss_bytes: peak};
  } finally {
    clearInterval(timer);
    await reading;
  }
}

let browser;
try {
  browser = await chromium.launch({executablePath: browserFile});
  const data = {wheel: basename(wheel), requestsWheel: requestsFilename};
  async function newPage() {
    const page = await browser.newPage();
    page.on("console", message => console.error(message.text()));
    page.on("requestfailed", request => console.error(request.url(), request.failure()));
    page.on("pageerror", error => console.error(error));
    return page;
  }
  if (workloads) {
    const client = await browser.newBrowserCDPSession();
    const results = [];
    for (const options of workloads) {
      const plannedRows = Math.max(1, Math.round(options.records * (1 - options.duplicate_fraction))) *
        options.passages;
      const estimatedMatrixBytes = plannedRows * options.dimensions * 4;
      if (estimatedMatrixBytes > options.max_matrix_mib * 1024 ** 2) {
        results.push({options, estimatedMatrixBytes, skipped: "matrix budget"});
        continue;
      }
      console.error(`Benchmarking ${options.name} (${options.records} records)`);
      const page = await newPage();
      try {
        const measurement = await peakRendererRss(client, () => runWorker(page, {
          ...data, performanceCase: options, timeout: workloadTimeout,
        }));
        assert(measurement.performance, "Worker returned no benchmark measurements");
        results.push({options, ...measurement});
      } catch (error) {
        // A stress-case timeout or renderer crash should preserve completed workloads.
        results.push({options, error: String(error)});
      } finally {
        await page.context().close();
      }
    }
    console.log(JSON.stringify({
      benchmark_version: 1,
      chromium: browser.version(),
      host: {platform: platform(), kernel: release(), cpus: availableParallelism(), memory_bytes: totalmem()},
      results,
    }, null, 2));
    if (results.some(result => result.error)) process.exitCode = 1;
  } else {
    const page = await newPage();
    const results = await runWorker(page, {
      ...data, timeout: 120000, inference: Boolean(model),
      benchmark: process.env.ANALYTICS_SPIKE_BENCHMARK === "1",
      inferenceTexts: JSON.parse(readFileSync(assets.get("/fixture.json"), "utf8")).inference_texts,
    });
    assert.equal(results.analytics.crossOriginIsolated, false);
    assert.equal(results.umap.points.length, results.analytics.workflow.analysis.projection.points.length);
    assert(results.umap.points.every(point => Number.isFinite(point.x) && Number.isFinite(point.y)));
    if (process.env.ANALYTICS_SPIKE_SESSION === "1") {
      const sessionPage = await newPage();
      try {
        await sessionPage.goto(`http://127.0.0.1:${server.address().port}`);
        results.session = await sessionPage.evaluate(async configuration => {
          const {checkSession} = await import("/session-check.mjs");
          let timeout;
          try {
            return await Promise.race([
              checkSession(configuration),
              new Promise((_, reject) => {
                timeout = setTimeout(() => reject(new Error("Session check timed out")), 120000);
              }),
            ]);
          } finally {
            clearTimeout(timeout);
          }
        }, {...data, inference: Boolean(model), memoryBudgetMiB: 4});
      } finally {
        await sessionPage.context().close();
      }
    }
    results.chromium = browser.version();
    console.log(JSON.stringify(results, null, 2));
  }
} finally {
  await browser?.close();
  server.close();
}
