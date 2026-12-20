const started = performance.now();

function report(phase, data) {
  self.postMessage({phase, ...data});
}

function heapCapacity(py) {
  return py._module.HEAPU8?.buffer.byteLength ?? null;
}

async function transferProbe(kind) {
  const values = new Float32Array(262144);
  values.fill(0.125);
  const start = performance.timeOrigin + performance.now();
  const receivedAt = await new Promise(resolve => {
    self.addEventListener("message", event => resolve(event.data.receivedAt), {once: true});
    const payload = kind === "json" ? JSON.stringify(Array.from(values)) : values.buffer;
    self.postMessage({phase: "transfer", kind, payload}, kind === "buffer" ? [payload] : []);
  });
  return receivedAt - start;
}

async function runPerformanceCase(py, options) {
  const startup = performance.now() - started;
  const source = await (await fetch("/performance.py")).text();
  py.globals.set("workload_config", JSON.stringify(options));
  py.runPython(source + "\nsteps = workload(json.loads(workload_config))");
  const metrics = {};
  let peak = heapCapacity(py);
  for (;;) {
    const entry = JSON.parse(py.runPython("next_measurement(steps)"));
    if (!entry) break;
    const capacity = heapCapacity(py);
    if (capacity !== null) peak = Math.max(peak ?? 0, capacity);
    const [stage, result] = entry;
    if (stage !== "sample") metrics[stage] = {...result, python_wasm_capacity_bytes: capacity};
    await new Promise(resolve => setTimeout(resolve, 0));
  }
  report("performance", {
    startup_ms: startup,
    sampled_peak_python_wasm_capacity_bytes: peak,
    metrics,
    transfer_1mib: {json_ms: await transferProbe("json"), array_buffer_ms: await transferProbe("buffer")},
  });
}

self.onmessage = async ({data}) => {
  if (data.phase === "transfer_ack") return;
  try {
    console.info("Worker loading Pyodide");
    const {loadPyodide} = await import("/pyodide/pyodide.mjs");
    const py = await loadPyodide({indexURL: "/pyodide/"});
    console.info("Worker loading Python packages");
    await py.loadPackage(["sqlite3", "numpy", "scikit-learn", "micropip", "requests", "tzdata"]);
    await py.runPythonAsync(`
import micropip
await micropip.install(["/wheel/${data.requestsWheel}", "/wheel/${data.wheel}"], deps=False)
import json, sys, sqlite3, numpy, sklearn, requests
from regulations_public_comments import CommentsDownloader
CommentsDownloader("demo")
`);
    if (data.performanceCase) {
      await runPerformanceCase(py, data.performanceCase);
      report("done", {});
      return;
    }
    py.FS.mkdir("/scripts");
    py.FS.writeFile("/scripts/example.py", await (await fetch("/example.py")).text());
    py.FS.writeFile("/fixture.json", await (await fetch("/fixture.json")).text());
    const result = JSON.parse(py.runPython(`
import runpy, importlib.util
example = runpy.run_path("/scripts/example.py")
fixture = json.load(open("/fixture.json"))
json.dumps({
    "workflow": example["run"](fixture),
    "versions": {
        "python": sys.version.split()[0], "numpy": numpy.__version__,
        "sklearn": sklearn.__version__, "sqlite": sqlite3.sqlite_version,
        "requests": requests.__version__,
        "numba_available": importlib.util.find_spec("numba") is not None,
        "umap_available": importlib.util.find_spec("umap") is not None,
    },
})
`));
    report("analytics", {
      ...result, crossOriginIsolated: self.crossOriginIsolated,
      elapsed_ms: performance.now() - started,
    });

    // This spike passes only fitted representative rows to the visualization adapter.
    importScripts("/umap/umap-js.js");
    const points = result.workflow.analysis.projection.points;
    py.globals.set("result_json", JSON.stringify(result));
    const vectors = JSON.parse(py.runPython(`
from regulations_public_comments.analytics import Comment, EmbeddingModel, Passage, make_embeddings
comments = [Comment(**r) for r in fixture["dataset"]["comments"]]
rows = fixture["passage_rows"]
embedding = make_embeddings(comments, [Passage(**r["passage"]) for r in rows],
                           [r["vector"] for r in rows], EmbeddingModel(**fixture["model"]))
ids = sorted(json.loads(result_json)["workflow"]["analysis"]["topics"]["fitted_ids"])
json.dumps([embedding.vectors_by_record()[key].tolist() for key in ids])
`));
    async function project(rows, neighbors) {
      let seed = 42;
      const random = () => {
        seed = (Math.imul(1664525, seed) + 1013904223) >>> 0;
        return seed / 4294967296;
      };
      const start = performance.now();
      const projection = new self.UMAP.UMAP({
        nComponents: 2, nNeighbors: neighbors, minDist: 0.1, random,
        distanceFn: (a, b) => Math.max(0, 1 - a.reduce((sum, value, i) => sum + value * b[i], 0)),
      });
      const epochs = projection.initializeFit(rows);
      let complete = 0;
      while (complete < epochs) {
        for (let next = Math.min(complete + 10, epochs); complete < next;) {
          complete = projection.step();
        }
        if (complete < epochs) await new Promise(accept => setTimeout(accept, 0));
      }
      return {elapsed_ms: performance.now() - start, coordinates: projection.getEmbedding()};
    }
    const small = await project(vectors, 4);
    report("umap", {
      elapsed_ms: small.elapsed_ms,
      points: small.coordinates.map(([x, y], i) => ({record_id: points[i].record_id, x, y})),
    });

    if (data.benchmark) {
      py.FS.writeFile("/scripts/benchmark.py", await (await fetch("/benchmark.py")).text());
      const metrics = JSON.parse(py.runPython(`
benchmark = runpy.run_path("/scripts/benchmark.py")
json.dumps(benchmark["search_benchmark"](10000, 30))
`));
      report("search_benchmark", {
        ...metrics, python_wasm_heap_bytes: heapCapacity(py),
      });
      const synthetic = JSON.parse(py.runPython('json.dumps(benchmark["projection_inputs"]().tolist())'));
      const large = await project(synthetic, 15);
      py.globals.set("coordinates_json", JSON.stringify(large.coordinates));
      const overlap = py.runPython(`
benchmark["neighborhood_overlap"](benchmark["projection_inputs"](),
                                  numpy.asarray(json.loads(coordinates_json)))
`);
      report("umap_benchmark", {
        points: synthetic.length, elapsed_ms: large.elapsed_ms, neighbor_overlap_at_10: overlap,
      });
    }

    if (data.inference) {
      const t1 = performance.now();
      const {loadMiniLM} = await import("/minilm.mjs");
      const model = await loadMiniLM();
      const initialization_ms = performance.now() - t1;
      const evaluations = [];
      for (const text of data.inferenceTexts) {
        const t2 = performance.now();
        const {vector, tokenCount, passages} = await model.embed(text);
        evaluations.push({vector: Array.from(vector), token_count: tokenCount,
          elapsed_ms: performance.now() - t2, passages});
      }
      report("inference", {initialization_ms, evaluations});
    }
    report("done", {});
  } catch (error) {
    report("error", {error: String(error.stack ?? error)});
  }
};
