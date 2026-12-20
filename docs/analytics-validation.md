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

The original timing corpus contains 11 labeled records and 10,000 copies of exact template variants. With the updated grouping algorithm, all six tested settings had precision and recall of 1.00 on those four labeled pairs. Word trigrams at the default 0.85 threshold took 35 ms on the Linux CPython 3.12 run.

### Labeled accuracy evaluation

The [quality fixture](../examples/analytics/quality.json) adds a 20-comment repeated-text corpus and a separate 30-comment corpus with topic labels and eight graded search queries. It covers shared boilerplate, personalized signatures, an OCR substitution, reordered clauses, Spanish comments, comparisons, signs, and units. Search judgments include exact terms, paraphrases, a passage after a long procedural opening, and a personalization that remains discoverable when collapsing a repeated group.

Run the evaluation with the pinned MiniLM model and analytics and inference extras installed.

```sh
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 uv run --no-sync python \
  scripts/benchmark_analytics.py --only quality --model-dir build/minilm
```

With word trigrams at 0.85, the original grouping algorithm found all 12 repeated pairs and produced 45 false positives. The updated algorithm retained all 12 with zero false positives. Raising the trigram threshold to 0.90 missed four pairs involving reordered text. Word bigrams and character 5-grams also recovered all pairs at 0.85. The two tested LSH layouts (16 bands of four and eight bands of eight) produced identical outcomes in this fixture. The default settings stay in place.

On real MiniLM vectors from the 30 synthetic texts, HDBSCAN assigned 90% of records and scored 0.62 on adjusted Rand index against the topic labels. HDBSCAN after ten-dimensional PCA scored the same. Four-cluster MiniBatch K-means scored 0.50 with seed 42 and 0.77 with seed 7. Agreement across the two K-means runs was 0.45 by adjusted Rand index. All runs left the three labeled noise texts unassigned. HDBSCAN combined transport and airport noise in one cluster and created a cluster characterized by procedural wording. These outcomes show why the noise and keyword outputs remain useful for checking a clustering run, even when all three planted noise texts are rejected.

| Mode | Recall@20 | Precision@10 | Mean reciprocal rank | nDCG@10 |
| --- | ---: | ---: | ---: | ---: |
| Keyword phrase | 0.306 | 0.050 | 0.500 | 0.393 |
| Semantic | 0.875 | 0.375 | 0.792 | 0.789 |
| Smart | 1.000 | 0.388 | 1.000 | 0.976 |

Keyword and smart search both returned the intended source span in the first three collapsed hits for the long passage and personalized form letter. Semantic search did so for the long passage. Reducing the smart candidate pool from 100 to 20 or its reciprocal rank constant from 60 to 10 made no difference on these eight queries. The corpus is too small to establish either tuning value. These measurements describe the synthetic fixture and should be repeated on labeled agency-specific collections before tuning production defaults.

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

## Chromium workload benchmark

The worker benchmark uses the installed wheel and the public analytics API. Supplied
embeddings are seeded random vectors so the search timing is repeatable. Run the
[separate quality evaluation](#labeled-accuracy-evaluation) for retrieval relevance.

```sh
scratch=build/analytics-spike
uv build --wheel --out-dir "$scratch"
ANALYTICS_SPIKE_WORKLOADS=scripts/analytics_spike/workloads.json \
  node scripts/analytics_spike/run.mjs "$scratch" \
  "$scratch/regulations_public_comments-2.0.0-py3-none-any.whl" > "$scratch/workloads.json"
```

Use the browser dependencies from the setup above. The worker workload suite does
not need MiniLM assets. To time WASM MiniLM and JS UMAP, run the original
compatibility command with its model argument and `ANALYTICS_SPIKE_BENCHMARK=1`.
The workload suite times a bounded sample of HDBSCAN and PCA independently of the
search corpus size.

Each case initializes a fresh worker, uses a deterministic seed, and measures
keyword, semantic, and smart searches at 1%, 10%, 50%, 90%, and 100% document
coverage. The output includes raw latency samples, the first query in each series
and warm p50/p95 values, the actual passage count, and first-hit IDs to help detect
ranking changes. Initial loading is reported separately. The baseline corpus
varies exact duplicates, passage count, document count, and missing data. Each
case also measures selection, summary, breakdown, and timelines with and without
a bounded category count.

Use [the stress workloads](../scripts/analytics_spike/workloads-stress.json) for
100,000 and 250,000 records, or pass a custom JSON array. Workloads accept
`name`, `records`, `duplicate_fraction`, `passages`, `documents` (at least 100 for
the 1% selection), `dimensions`, `queries`, `seed`, and `fit_records`. The
`max_matrix_mib` option skips a case before worker startup when the estimated
raw float32 passage matrix exceeds the cap. This estimate covers one matrix.
Build-time copies and Python objects can require substantially more memory.
The `dense_bucket_budget` option skips the all-document dense timeline when its
estimated date/category cross-product exceeds the cap. Cases that time out or
crash are recorded alongside completed cases and produce a nonzero exit code.
Set `ANALYTICS_SPIKE_TIMEOUT_MS` to change the per-case timeout.

Memory figures report Pyodide's allocated linear memory capacity at stage
boundaries and the sampled sum of Chromium renderer RSS on Linux. The latter
is sampled every 100 ms, may double-count shared pages, and excludes the browser
and GPU processes. A missing RSS reading is reported as null. Capacity can stay
high after Python frees objects, so it cannot establish a leak. The observer records main-thread
tasks of at least 50 ms. Chromium also exposes coarse page JS heap snapshots
before and after each case. A 1 MiB Float32Array probe measures worker-to-page
receipt including JSON serialization or transferable buffer handling. Evaluate
real corpus hydration and cancellation separately. Judge comparative results on
the same host using repeated runs.

### Baseline before browser optimizations

Headless Chromium 156 and Pyodide 0.28.3 ran the three default cases on Linux with
a two-core quota. Timings are milliseconds. Query and statistics rows are warm
p95 values. Grouping and dense timeline build rows are single observations.

| Operation | 1,000 records | 10,000 records | 50,000 records |
| --- | ---: | ---: | ---: |
| Keyword, all records | 8.9 | 254.5 | 753.2 |
| Semantic, all records | 2.1 | 7.9 | 51.0 |
| Semantic, 90% selected | 4.1 | 45.3 | 209.7 |
| Smart, 10% selected | 6.4 | 42.3 | 140.0 |
| Smart, 90% selected | 12.6 | 275.3 | 792.4 |
| Document filter | 0.6 | 8.6 | 65.5 |
| Timeline, top 10 documents | 65.2 | 168.1 | 745.6 |
| Timeline, all documents | 205.0 | 303.6 | Skipped by bucket budget |
| Duplicate grouping | 799.6 | 8,211.9 | 29,865.3 |
| Peak Pyodide capacity (MiB) | 149.1 | 257.8 | 656.4 |
| Peak sampled renderer RSS (MiB) | 671.1 | 771.0 | 1,101.5 |

The cases indexed 968, 15,542, and 73,404 passages, respectively. The browser
recorded zero main-thread tasks of at least 50 ms during the worker cases. The
1 MiB transport probe took 61–70 ms using JSON and 0.3–0.8 ms using a transferable
buffer. Initialization took 13.3–16.5 seconds, including package loading and
wheel installation. The 10,000-record run put broad keyword and smart searches
above the respective 100 ms and 250 ms targets, and the top-10 timeline above
150 ms. The semantic latency increase from full coverage to 90% makes broad
filtered vector scoring a separate optimization priority.

### After browser performance changes

The same Chromium/Pyodide workloads, inputs, and query limits produced the
following results. Every measured first-hit ID matched the baseline.

| Operation | 10,000 baseline → optimized | 50,000 baseline → optimized |
| --- | ---: | ---: |
| Keyword, all records, p95 | 254.5 → 16.8 ms | 753.2 → 82.4 ms |
| Semantic, 90% selected, p95 | 45.3 → 17.2 ms | 209.7 → 95.2 ms |
| Smart, 10% selected, p95 | 42.3 → 16.3 ms | 140.0 → 41.2 ms |
| Smart, 90% selected, p95 | 275.3 → 30.3 ms | 792.4 → 256.3 ms |
| Timeline, top 10 documents, p95 | 168.1 → 99.6 ms | 745.6 → 486.0 ms |
| Timeline, top 10 documents, reused statistics index, p95 | 168.1 → 94.9 ms | 745.6 → 211.1 ms |
| Duplicate grouping | 8.21 → 1.46 s | 29.87 → 7.61 s |
| Sampled WASM capacity | 257.8 → 257.8 MiB | 656.4 → 569.1 MiB |
| Sampled renderer RSS | 771.0 → 754.0 MiB | 1,101.5 → 1,075.5 MiB |

Search extracts FTS highlights after final ranking. It filters in SQL for
narrow selections and checks membership as matching rows stream out for broad
selections. A row-ID filter was tried and discarded after the 10,000-record
workload spent over a minute in the browser case. Semantic search scores broad
filters without copying selected vectors and caps sparse vector gathers at
about 1 MiB. It incrementally ranks the highest-scoring passage rows and keeps
ties together. The benchmarks exercised normal and highly selective eligibility.
The 50,000-record case still puts smart search at 90% and stacked timelines above
the 10,000-record latency targets.

The reusable statistics index cost 37 ms and 280 ms to prepare at 10,000 and
50,000 records. Sparse all-document stacks used 7,345 and 50,000 occupied buckets
respectively, compared with 36,600 and 366,000 dense slots. The larger dense
stack exceeded the benchmark's bucket budget. These are synthetic desktop
measurements. The duplicate corpus has many distinct quantity signatures,
which lets the quantity guard skip work that remains necessary for near-copy
variants with identical quantities. Some small-case metrics and one-time build
costs rose in the comparison, and timings varied between runs.

### Stress workloads and CI

The optimized analytics APIs completed both larger workloads in headless
Chromium. The 100,000-record case with 75% duplicate text used 695 MiB of WASM
capacity and took 599 ms at p95 for the top-10 timeline with a reused statistics
index. The 250,000-record case with 95% duplicate text used 446 MiB and took
4.2 seconds for the same operation. The lower memory figure reflects the
smaller number of unique passages. A separate 250,000-record case without
duplicates was stopped before allocating an estimated 1.54 GB vector matrix.
These stress runs measured the analytics APIs in a browser worker. The reusable
session and IndexedDB checks below use a smaller fixture.

The Analytics validation workflow runs Chromium parity, worker lifecycle
checks, and a small workload on pull requests. Scheduled and manually dispatched
runs also exercise the full workload presets and native MiniLM and UMAP. Timing
samples are retained as artifacts so changes can be compared on similar runners.

## Browser worker integration

Set `ANALYTICS_SPIKE_SESSION=1` on the compatibility command to exercise
the reusable worker, including a cancelled collection replacement,
superseded queries, collection metadata, stale caches, budget rejection,
typed-array transfers, and Unicode evidence offsets. Pass the model directory
to also verify model reuse and returned inference vectors.

The [worker client](../scripts/analytics_spike/session-client.mjs) drives a
single initialized Pyodide worker. Submit `init` with the two wheel filenames
and optional `memoryBudgetMiB` and `inference` options. Submit `load` with a dataset,
optional algorithm settings, and optional embedding model and passage metadata.
Supply row-aligned little-endian float32 vectors in a transferable `ArrayBuffer`.
A successful load returns fingerprints, collection coverage, and a cache key for
the supplied matrix. The [IndexedDB adapter](../scripts/analytics_spike/session-cache.mjs)
saves one matrix and its specification per cache name. Keep a copy of the bytes
if you transfer the matrix before saving. To use the saved matrix, pass its
specification, buffer, and `cache_key` on load. The worker recomputes the key
from the dataset, specification, and exact bytes and rejects mismatches. The
integration probe reports write, read, and rehydration timing for its small
fixture. Those timings characterize the worker path and do not predict large
collection storage latency.

After loading, submit `query` or `timeline` with the Python API's JSON arguments.
A semantic query takes its vector in a transferred buffer. Timelines are sparse
by default. The optional `infer` action returns a transferred query vector and
reuses the same local MiniLM session. The worker accepts one active operation
and keeps only the latest queued query. The client discards replies from
superseded queries. Cancel through the returned job handle. A cancelled or
failed load preserves the current collection. `reset` releases the current
collection, and closing the client terminates the worker and releases its heap.

The worker preflights estimated data and temporary matrix allocations against a
configurable budget. Browser, Pyodide package, and model overhead are separate.
Allocation estimates cannot guarantee that a device has enough free memory.
Cancellation takes effect between Python stages, batches of repeated-text
signatures, and MiniLM windows.
A synchronous Python or ONNX call must return before the worker can acknowledge
cancellation. Chromium integration checks exact Unicode code-point spans for
FTS and supplied passages. Transformers.js 3.7.2 does not expose original
token offsets, so the browser model returns query vectors and cannot derive
source passage offsets.
