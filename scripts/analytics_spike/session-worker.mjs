// Single-collection worker. The page transfers buffers and receives compact results.
import {loadMiniLM} from "./minilm.mjs";

const MiB = 1024 ** 2;
const yieldToMessages = () => new Promise(resolve => setTimeout(resolve, 0));

export function startAnalyticsWorker(scope = self) {
  let py;
  let booting;
  let model;
  let allowInference = false;
  let active;
  let pendingQuery;
  let currentBytes = 0;
  let currentDimensions = null;
  let budgetBytes = 512 * MiB;

  const publish = (job, phase, detail = {}) => scope.postMessage({id: job.id, phase, ...detail});

  async function boot(job) {
    const {wheel, requestsWheel, inference = false, memoryBudgetMiB = 512} = job;
    if (!Number.isSafeInteger(memoryBudgetMiB) || memoryBudgetMiB < 1) {
      throw new Error("Expected a positive integer memory budget in MiB");
    }
    const {loadPyodide} = await import("./pyodide/pyodide.mjs");
    const runtime = await loadPyodide({indexURL: "./pyodide/"});
    await runtime.loadPackage(["sqlite3", "numpy", "scikit-learn", "micropip", "requests", "tzdata"]);
    runtime.globals.set("wheel_urls", JSON.stringify(["/wheel/" + wheel, "/wheel/" + requestsWheel]));
    await runtime.runPythonAsync(`
import json, micropip
await micropip.install(json.loads(wheel_urls), deps=False)
`);
    const response = await fetch("./session.py");
    if (!response.ok) throw new Error("Could not load the analytics worker bridge");
    runtime.runPython(await response.text());
    runtime.runPython("current_session = None");
    budgetBytes = memoryBudgetMiB * MiB;
    allowInference = inference;
    py = runtime;
  }

  function checkLoad(payload, buffer) {
    const {dataset, embeddings} = payload;
    const records = dataset?.comments;
    if (!Array.isArray(records)) throw new Error("Expected a dataset with a comments array");
    let matrixBytes = 0;
    let dimensions = null;
    if (embeddings) {
      const columns = embeddings.model?.dimensions;
      const rows = embeddings.passages?.length;
      if (!Number.isSafeInteger(columns) || columns < 1 || !Number.isSafeInteger(rows)) {
        throw new Error("Invalid embedding matrix shape");
      }
      matrixBytes = rows * columns * 4;
      dimensions = columns;
      if (!(buffer instanceof ArrayBuffer) || buffer.byteLength !== matrixBytes) {
        throw new Error("Expected a row-aligned little-endian float32 embedding buffer");
      }
    } else if (buffer !== undefined) {
      throw new Error("Embedding buffer requires an embedding specification");
    }
    // The JSON payload is serialized once below. Account for object/index
    // overhead, text copies and a conservative build-time matrix multiplier.
    if (512 * records.length + 6 * matrixBytes + currentBytes > budgetBytes) {
      throw new Error("Collection exceeds the worker memory budget. Reduce the collection or embeddings.");
    }
    const serialized = JSON.stringify(payload);
    const resident = 512 * records.length + 4 * serialized.length + 2 * matrixBytes;
    const peak = resident + 4 * matrixBytes + currentBytes;
    if (peak > budgetBytes) {
      throw new Error("Collection exceeds the worker memory budget. Reduce the collection or embeddings.");
    }
    return {serialized, resident, dimensions};
  }

  async function checkpoint(job, stage) {
    if (stage) publish(job, "progress", {stage});
    await yieldToMessages();
    if (job.cancelled) throw new Error("Job cancelled");
  }

  async function run(job) {
    if (job.action === "load") {
      const {serialized, resident, dimensions} = checkLoad(job.payload, job.buffer);
      await checkpoint(job, "input");
      py.globals.set("request_json", serialized);
      py.globals.set("request_buffer", job.buffer ? new Uint8Array(job.buffer) : null);
      try {
        py.runPython("pending_session = BrowserSession(json.loads(request_json), request_buffer)");
      } finally {
        py.globals.delete("request_json");
        py.globals.delete("request_buffer");
        delete job.buffer;
      }
      await checkpoint(job, "embeddings");
      for (;;) {
        const stage = py.runPython("pending_session.advance()");
        if (!stage) break;
        await checkpoint(job, stage);
      }
      const result = JSON.parse(py.runPython("pending_session.open_index()"));
      await checkpoint(job, "index");
      py.runPython(`
if current_session is not None:
    current_session.close()
current_session, pending_session = pending_session, None
`);
      currentBytes = resident;
      currentDimensions = dimensions;
      return result;
    }

    if (job.action === "reset") {
      py.runPython(`
if current_session is not None:
    current_session.close()
    current_session = None
`);
      currentBytes = 0;
      currentDimensions = null;
      return null;
    }

    if (job.action === "infer") {
      if (!allowInference) throw new Error("MiniLM inference was not enabled");
      if (typeof job.text !== "string" || job.text.length > 100_000) {
        throw new Error("Expected an inference string of at most 100,000 UTF-16 code units");
      }
      model ??= await loadMiniLM();
      await checkpoint(job, "model");
      const {vector, tokenCount, passages} = await model.embed(job.text, () => checkpoint(job, "window"));
      return {vector: vector.buffer, token_count: tokenCount, passages};
    }

    if (!currentBytes) throw new Error("Load a dataset first");
    if (job.buffer !== undefined && (job.action !== "query" || currentDimensions === null ||
        !(job.buffer instanceof ArrayBuffer) || job.buffer.byteLength !== 4 * currentDimensions)) {
      throw new Error("Query vector must match the loaded embedding dimensions");
    }
    await checkpoint(job);
    py.globals.set("request_json", JSON.stringify(job.payload ?? {}));
    if (job.buffer) py.globals.set("request_buffer", new Uint8Array(job.buffer));
    else py.runPython("request_buffer = None");
    try {
      const expression = job.action === "query"
        ? "current_session.query(json.loads(request_json), request_buffer)"
        : "current_session.timeline(json.loads(request_json))";
      const result = JSON.parse(py.runPython(expression));
      // Pending page events can supersede a result from a synchronous Python call.
      await checkpoint(job);
      return result;
    } finally {
      py.globals.delete("request_json");
      py.globals.delete("request_buffer");
    }
  }

  async function execute(job) {
    active = job;
    try {
      const result = await run(job);
      if (result?.vector instanceof ArrayBuffer) {
        scope.postMessage({id: job.id, phase: "result", result}, [result.vector]);
      } else {
        publish(job, "result", {result});
      }
    } catch (error) {
      publish(job, job.cancelled ? "cancelled" : "error", {message: String(error.message)});
    } finally {
      if (job.action === "load") {
        py.runPython(`
if globals().get("pending_session") is not None:
    pending_session.close()
pending_session = None
`);
      }
      active = undefined;
      if (pendingQuery) {
        const next = pendingQuery;
        pendingQuery = undefined;
        void execute(next);
      }
    }
  }

  scope.addEventListener("message", async ({data: job}) => {
    if (job.action === "cancel") {
      if (pendingQuery?.id === job.id) {
        publish(pendingQuery, "cancelled");
        pendingQuery = undefined;
      }
      if (active?.id === job.id) active.cancelled = true;
      return;
    }
    if (job.action === "init" && !py && !booting) {
      try {
        booting = boot(job);
        await booting;
        publish(job, "result");
      } catch (error) {
        publish(job, "error", {message: String(error.message)});
      } finally {
        booting = undefined;
      }
      return;
    }
    if (!py || !["load", "query", "timeline", "reset", "infer"].includes(job.action)) {
      publish(job, "error", {message: "Unknown action or worker is not initialized"});
      return;
    }
    // Do not use caller-supplied job state for cancellation.
    job.cancelled = false;
    if (!active) {
      void execute(job);
    } else if (job.action === "query") {
      if (pendingQuery) publish(pendingQuery, "cancelled");
      if (active.action === "query") active.cancelled = true;
      pendingQuery = job;
    } else {
      publish(job, "error", {message: "Worker is busy"});
    }
  });
}

startAnalyticsWorker();
