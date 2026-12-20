# Phase 1 validation

For installation and a small example, see the [quick start](analytics.md).

All corpora and sources in these checks are synthetic. Timings are measurements from one Linux x86-64 Cloud environment with an AMD EPYC 9V74, three visible logical CPUs, and native OpenBLAS and OpenMP limited to one thread for the benchmarks. Browser timings come from headless Chromium on that same machine. The fixture and its expected results are included in the repository.

## Verified runtimes

| Runtime | Verified |
| --- | --- |
| Linux CPython 3.11.18, 3.12.14, 3.13.18, 3.14.10 | Offline test suite, supplied-vector analytics, FTS5, and regression coverage above the existing 90% gate. |
| Native UMAP | `umap-learn` 0.5.12 and Numba 0.68.1 verified on Linux CPython 3.11, 3.12, and 3.14. PCA is selectable everywhere NumPy is installed. |
| Native MiniLM | Quantized ONNX Runtime 1.32.0 and tokenizers 0.23.3 verified on Linux CPython 3.11, 3.12, and 3.14. |
| Lean distribution | The wheel and source distribution install with pip. The downloader and both CLI entry points load independently of the optional numeric dependencies. |
| Pyodide 0.28.3 in Chromium 156.0.8078.79 | Python 3.13.2, NumPy 2.2.5, scikit-learn 1.7.0, SciPy 1.14.1, SQLite 3.39.0 with FTS5 and JSON, and Requests 2.32.5. Tested the wheel from a dedicated worker on loopback without cross-origin isolation. |
| Browser adapters | Transformers.js 3.7.2 with single-threaded ONNX WASM and model revision `751bff37182d3f1213fa05d7196b954e230abad9`. Pyodide’s package catalog lacks native UMAP and Numba. The spike used `umap-js` 1.4.0 and exercised PCA through the same Python wheel. |

**December 20, 2026.** The package caps Python support at 3.14 because ONNX Runtime 1.32.0 has no Python 3.15 wheels and the local MiniLM model depends on it. Revisit the cap when ONNX Runtime publishes Python 3.15 wheels for the platforms we support. Verify that the inference extra installs and runs the local MiniLM smoke test before updating the Python requirement and CI matrix. [ONNX Runtime release files](https://pypi.org/project/onnxruntime/#files)

The worker loads `sqlite3` explicitly before importing the package. Its bundled Requests 2.32.4 is below the package floor, so the runner installs a Requests 2.32.5 wheel before importing the downloader. The package catalog also omits datasketch, so the duplicate pipeline uses a standard-library MinHash/LSH implementation. The worker uses the synthetic fixture and the downloader constructor. Live API requests remain opt-in. The Windows job in CI and browser/device combinations beyond this Chromium worker were outside the local run.

The native and Pyodide workflow matched counts, duplicate groups, topics and keywords, coverage, timelines, search ranking and source evidence. PCA coordinates agreed within absolute tolerance `1e-4`. With the same ONNX and tokenizer assets, model vector cosine was 1.0000 for the short input and 0.9999 for the two-window input. The comparison checked matching token and window counts, unit length, and a cosine floor of 0.995. The spike demonstrates numerical parity for those inputs. Browser boundary work still includes validating Unicode source offsets when building passages.

## Native quality and runtime

### Repeated text

The duplicate benchmark scores four labeled repeated pairs across 11 labeled records plus 10,000 copies of exact template variants. Lower thresholds and character shingles merged a reordered version with the labeled template text. The word-trigram default preserves the test’s personalized-template matches while keeping that case separate.

| Shingles | Jaccard | Pair precision | Pair recall | Time |
| --- | ---: | ---: | ---: | ---: |
| Word trigrams | 0.80 | 0.57 | 1.00 | 49 ms |
| Word trigrams | 0.85 | 1.00 | 1.00 | 49 ms |
| Word trigrams | 0.90 | 1.00 | 1.00 | 49 ms |
| Character 5-grams | 0.80, 0.85, 0.90 | 0.57 | 1.00 | 71–80 ms |

The labeled sample covers short text, personalized signatures, shared boilerplate, negation and reordered passages. The large tail exercises collapsing exact repeated records. Precision and recall on agency-specific filings remain to be measured.

### Topics and embeddings

On the shared fixture, the three assigned themes read as wetland restoration, electric bus charging, and clinic privacy. Their keywords match the source representatives. The harvest festival record remained unassigned. Three other original text records lacked supplied vectors, and attachments stayed outside the text analysis.

On the separate 525-message benchmark with 32-dimensional vectors, direct HDBSCAN and HDBSCAN after PCA to 16 dimensions each recovered five coherent synthetic themes and left all 25 planted noise points unassigned. Their keywords identified the intended wetland, aircraft, clinic, fishing and charging themes. Direct clustering took 589 ms including the first scikit-learn import, and the subsequent PCA run took 14 ms. MiniBatch K-means recovered the same themes with 34 and 35 unassigned across seeds 42 and 7, respectively, including the 25 planted noise points in each run. Those runs took 15 and 7 ms. The ease of this synthetic corpus limits how far these results generalize.

The pinned 22,972,370-byte ONNX artifact transferred in 4.33 s in a separate Hugging Face download from this machine. Loading and verifying it in native Python took 203 ms. First embedding of the three synthetic documents took 309 ms, and warm median embedding took 195 ms over five total passages. Native query inference took 2.1–2.9 ms on the three short benchmark queries. All three top semantic hits matched the expected record. The long electric bus query retrieved a passage at code-point offsets 2505–3785, after more than 2,500 characters of procedural text. Browser initialization from a loopback model server and WASM instantiation took 1.66 s. The browser short and two-window evaluations took 392 and 636 ms, respectively, including the first execution overhead in the short case.

### Retrieval and projection

The retrieval harness indexes 10,000 passages of width 384, runs 40 query iterations per mode natively and 30 in Pyodide, and separates query inference from retrieval. Both runtimes returned exact lexical evidence for all first 20 hits in the lexical relevance smoke test. The browser’s first hybrid query took 58 ms. Its warm p95 reached 20 ms without filters and 59 ms for the document-filtered case. Both were within the provisional 200 ms target in this run.

| Measurement | Native | Pyodide worker |
| --- | ---: | ---: |
| Normalize/index passage and document vectors | 182 ms | 629 ms |
| Build FTS index | 47 ms | 144 ms |
| Keyword p50 / p95 | 5.1 / 5.9 ms | 9.2 / 13.5 ms |
| Semantic p50 / p95 | 2.8 / 3.3 ms | 5.7 / 7.0 ms |
| Hybrid p50 / p95 | 7.7 / 8.5 ms | 15.7 / 20.2 ms |
| Hybrid p50 / p95 with 10% eligible | 17.7 / 20.7 ms | 34.1 / 58.9 ms |

The raw 10,000 × 384 float32 matrix is 15.36 MB. Native peak RSS for the combined benchmark was about 524 MiB including NumPy, ONNX and Numba. Pyodide’s linear memory capacity after search was about 258 MiB. It includes free space in the WebAssembly heap and excludes JS and ONNX memory. The browser worker took 15.8 s from entry through the first fixture run, including interpreter and package startup over loopback. These timings are desktop smoke measurements. Host contention and other device classes can change them substantially.

Projection used 500 normalized 32-dimensional points. The overlap metric is the fraction of each point’s original ten nearest neighbors still present among its ten nearest 2D neighbors.

| Method | Runtime | Mean overlap at 10 |
| --- | ---: | ---: |
| Native PCA | 2.3 ms | 0.162 |
| Native UMAP, first run including import/JIT | 14.9 s | 0.295 |
| Native UMAP, subsequent run | 697 ms | 0.295 |
| `umap-js` in the browser worker | 1.54 s | 0.298 |

The JS run yielded between epoch batches in the worker. Native and JS UMAP use different implementations, so they have separate coordinates. The browser spike associates all coordinates with the same stable representative IDs. Production browser work still needs projection job budgeting, persisted buffers and caches, browser offsets, cancellation integration, and responsiveness and total-memory measurement on representative devices and datasets.

## Reproduce

Use Node.js, curl, Chromium and the package's uv environment. The browser harness starts a loopback server only for its headless test and then closes it.

```sh
uv sync --locked --extra analytics --extra projection --extra inference
mkdir -p build
uv run --no-sync python -m regulations_public_comments.analytics.setup_model --directory build/minilm
uv run --no-sync python scripts/analytics_example.py > build/native.json
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --no-sync python \
  scripts/benchmark_analytics.py --model-dir build/minilm
```

Use `--only duplicate`, `--only topics`, `--only search`, `--only projection`, or `--only inference` to isolate runtime and RSS measurements. `--size` and `--queries` control the search benchmark. Set `ANALYTICS_MINILM_MODEL_DIR` to opt into the ONNX pytest case.

```sh
scratch=build/analytics-spike
uv run --no-sync python -m regulations_public_comments.analytics.setup_model --directory "$scratch/model"
model_url=https://huggingface.co/Xenova/all-MiniLM-L6-v2/resolve/751bff37182d3f1213fa05d7196b954e230abad9
for file in config.json tokenizer_config.json; do
  curl -fLSs "$model_url/$file" -o "$scratch/model/$file"
done

npm install --ignore-scripts --prefix "$scratch" pyodide@0.28.3 umap-js@1.4.0 \
  @huggingface/transformers@3.7.2 playwright-core@1.66.1
uv build --wheel --out-dir "$scratch"
ANALYTICS_SPIKE_BENCHMARK=1 node scripts/analytics_spike/run.mjs "$scratch" \
  "$scratch/regulations_public_comments-2.0.0-py3-none-any.whl" "$scratch/model" \
  > "$scratch/browser.json"
uv run --no-sync python scripts/analytics_example.py > "$scratch/native.json"
uv run --no-sync python scripts/analytics_spike/compare.py "$scratch/native.json" \
  "$scratch/browser.json" --model-dir "$scratch/model"
```

`CHROMIUM` can override the executable path. Omit the model directory from both commands to check only Python, FTS5 and the browser projection adapter. Omitting `ANALYTICS_SPIKE_BENCHMARK` skips the larger timing workloads.
