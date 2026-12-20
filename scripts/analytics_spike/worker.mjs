const started = performance.now();

function report(phase, data) {
  self.postMessage({phase, ...data});
}

self.onmessage = async ({data}) => {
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
        ...metrics, python_wasm_heap_bytes: py._module.HEAPU8?.buffer.byteLength ?? null,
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
      const {AutoModel, AutoTokenizer, Tensor, env, mean_pooling} =
        await import("/transformers/transformers.js");
      env.allowRemoteModels = false;
      env.allowLocalModels = true;
      env.localModelPath = "/model/";
      env.useBrowserCache = false;
      env.backends.onnx.wasm.numThreads = 1;
      env.backends.onnx.wasm.wasmPaths = "/transformers/";
      const tokenizer = await AutoTokenizer.from_pretrained("minilm");
      const model = await AutoModel.from_pretrained("minilm", {device: "wasm", dtype: "q8"});
      const initialization_ms = performance.now() - t1;
      const evaluations = [];
      for (const text of data.inferenceTexts) {
        const t2 = performance.now();
        const ids = tokenizer.encode(text, {add_special_tokens: false});
        const windows = [];
        for (let start = 0; start < ids.length; start += 222) {
          const chunk = ids.slice(start, start + 254);
          const input = [101, ...chunk, 102];
          const shape = [1, input.length];
          const mask = new Tensor("int64", new BigInt64Array(input.length).fill(1n), shape);
          const output = await model({
            input_ids: new Tensor("int64", BigInt64Array.from(input, BigInt), shape),
            attention_mask: mask,
            token_type_ids: new Tensor("int64", new BigInt64Array(input.length), shape),
          });
          const values = mean_pooling(output.last_hidden_state, mask).data;
          const norm = Math.hypot(...values);
          windows.push(Array.from(values, value => value / norm));
          if (start + 254 >= ids.length) break;
        }
        const vector = windows[0].map((_, index) =>
          windows.reduce((total, window) => total + window[index], 0) / windows.length);
        const norm = Math.hypot(...vector);
        evaluations.push({vector: vector.map(value => value / norm), token_count: ids.length,
          elapsed_ms: performance.now() - t2, passages: windows.length});
      }
      report("inference", {initialization_ms, evaluations});
    }
    report("done", {});
  } catch (error) {
    report("error", {error: String(error.stack ?? error)});
  }
};
