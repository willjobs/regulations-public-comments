# Python analytics reference

`regulations_public_comments.analytics` analyzes one docket, document, or imported collection. The functions consume in-memory records and vectors. Grouping and counts use the standard library. Keyword search requires the SQLite FTS5 and JSON functions provided by the tested runtimes.

Use your existing virtual environment, or create one using the steps in the
[quick start](analytics.md). The install commands below use the core analytics extra
and the optional local model. To install without cloning, use the default branch directly
from GitHub.

**pip**

```sh
python -m pip install "regulations-public-comments[analytics,inference] @ https://github.com/willjobs/regulations-public-comments/archive/refs/heads/master.zip"
```

**uv**

```sh
uv pip install "regulations-public-comments[analytics,inference] @ https://github.com/willjobs/regulations-public-comments/archive/refs/heads/master.zip"
```

From a checkout, use `python -m pip install '.[analytics]'` or `uv sync --extra analytics` for
the core tools. To add native MiniLM and UMAP, install all three extras.

**pip**

```sh
python -m pip install '.[analytics,inference,projection]'
```

**uv**

```sh
uv sync --extra analytics --extra inference --extra projection
```

Run the full supplied-vector example from the checkout. It emits the analysis result and a filtered hybrid query as JSON. The fixture includes multiple documents and dates, three topics, unassigned messages, a repeated-text group with exact and personalized variants, attachments, missing data, a partial collection, an empty error case, and sample map coordinates.

**pip**

```sh
python scripts/analytics_example.py
```

**uv**

```sh
uv run --no-sync python scripts/analytics_example.py
```

[Native example](../scripts/analytics_example.py) · [Synthetic fixture](../examples/analytics/synthetic.json) · [Validation and measured results](analytics-validation.md)

## Native workflow

```python
from regulations_public_comments.analytics import (
    Dataset,
    MiniLMProvider,
    Selection,
    analyze_dataset,
    build_search_index,
    comments_from_rows,
    embed_comments,
)

# rows can come from a downloader iterator or normalized row dictionaries. For a CSV path, use comments_from_csv.
records = comments_from_rows(rows)
dataset = Dataset(
    "collection-1",
    "import",
    records,
    status="unknown",
    provenance="Imported downloader CSV",
)
provider = MiniLMProvider()
embeddings = embed_comments(dataset.comments, provider, cache={})
result = analyze_dataset(dataset, embeddings=embeddings)

with build_search_index(
    dataset.comments,
    embeddings=embeddings,
    duplicates=result.duplicates,
    topics=result.topics.assignments,
) as index:
    query = "riparian buffers"
    found = index.query(
        query,
        vector=provider.embed_query(query),
        selection=Selection(start="2025-05-01", end="2025-06-01"),
        limit=20,
    )
    for hit in found.hits:
        print(hit.record_id, hit.evidence.text)
```

Use `text_variants(records)` to map exact original strings to variant IDs. To provide your own vectors, pass `Passage(variant_id, start, end)` records and a row-aligned array to `make_embeddings`. A document-level vector can be represented as one passage spanning the entire original text. To use topics or projection independently, pass a mapping from comment ID to document vector. Set `ProjectionSettings(method="pca")` for an explicit PCA projection.

### Local MiniLM assets

The inference extra uses the Apache-2.0 Xenova export of all-MiniLM-L6-v2 at revision
`751bff37182d3f1213fa05d7196b954e230abad9`. The native provider requires ONNX Runtime in
your environment. Run the model setup command after installation. [Runtime compatibility](analytics-validation.md#verified-runtimes)

**pip**

```sh
python -m regulations_public_comments.analytics.setup_model
```

**uv outside a checkout**

```sh
uv run --no-project python -m regulations_public_comments.analytics.setup_model
```

**uv from a checkout after syncing the extras**

```sh
uv run --no-sync python -m regulations_public_comments.analytics.setup_model
```

It fetches the matching `tokenizer.json` and `onnx/model_quantized.onnx` into a versioned
directory under `~/.cache/regulations-public-comments/minilm/`. It verifies downloaded files
and reuses cached files that pass verification. `MiniLMProvider()` loads from that cache.
For a custom location, use `--directory path/to/model` and pass the same path to
`MiniLMProvider("path/to/model")`. For offline setup, copy the two files at the pinned revision
into that directory, preserving the relative paths. The provider verifies both files when it opens
them. The browser spike also needs `config.json` and `tokenizer_config.json`.
[Pinned model files](https://huggingface.co/Xenova/all-MiniLM-L6-v2/tree/751bff37182d3f1213fa05d7196b954e230abad9)

The native provider adds CLS and SEP around up to 254 content tokens and advances by 222 with the default 32-token overlap. It uses attention-mask mean pooling and L2 normalization for 384-dimensional float32 vectors. Document vectors are the normalized mean of their passage vectors. `embed_comments` processes exact original strings once and batches token windows across variants. A caller-supplied mutable cache stores passage vectors keyed by source text, model/tokenizer/artifact revision, preprocessing and window. Persist that cache or keep it in memory according to the application. Use distinct model metadata for any incompatible provider or precision.

`progress(completed_variants, total_variants)` reports encoded or cached variants. `cancelled()` is checked between variants and inference batches. A cancelled run raises `AnalysisCancelled`, and finished cache entries remain reusable. Run expensive functions off the application’s main thread. Keep the index on the worker/thread that created its SQLite connection.

## JSON boundary 1.0

Python dataclasses define the fields. Use `dataclasses.asdict(dataset)` and `AnalysisResult.to_dict()` with `json.dumps(..., allow_nan=False)`. Tuples encode as arrays. `null` denotes missing source values or an unassigned category. The fixture is an example of this boundary. Use the version field before consuming a dataset or result.

| Object | Fields and interpretation |
| --- | --- |
| `Dataset` | `id`, `scope` (`docket`, `document`, `import`), `docket`, `documents`, `comments`, `collected_at`, `status` (`complete`, `partial`, `unknown`, `error`), `provenance`, `reported_count`, `problems`, `schema_version`. Source objects carry `id`, `title`, and `url`. The collected count is the length of `comments`. An API-reported count is a public-record count for the collection query. |
| `Comment` | Unique, nonblank `id`. `text` is the original inline text or null. Whitespace-only text stays in the source record and is ineligible for text analysis. `posted_at` and `received_at` are ISO dates or timestamps, independently nullable. `docket_id`, `document_id`, and `document_object_id` preserve source relationships. `source_url`, `author`, `organization`, and `attachment_count` are nullable. `attachment_urls` contains known links. `source_fields` retains the input row. |
| `DuplicateResult` | `assignments` covers all comment IDs with a group ID or null. Each group carries the original `representative_id` and `representative_text`, `record_ids`, `variant_ids`, and `size`. `variants` maps exact original strings to a representative record and all exact source IDs. `ungrouped_ids` includes both eligible ungrouped comments and records without inline text. |
| `Embeddings.manifest()` | `model`, chunk `settings`, `variants`, `passages`, `passage_shape`, `document_variant_ids`, `document_shape`, `indexed_record_ids`, `missing_record_ids`, and preprocessing `version`. Each passage carries `id`, `variant_id`, `start`, and `end`. Missing embedding coverage lists text-eligible source IDs with no indexed passage. |
| `TopicResult` | `assignments` covers all source IDs. `topics` contain `keywords`, `representative_ids`, `distinct_message_ids`, and `record_ids`. `fitted_ids` lists representatives with vectors. `representative_substitutions` maps each uncovered canonical group representative to the actual group member used for fitting and projection. `missing_embedding_ids` and `unassigned_ids` refer to distinct message representatives. Propagated topics on repeated submissions are approximate. Follow IDs back to the original records and source URLs. |
| `ProjectionResult` | `points` have `record_id`, `x`, and `y`, with one point per projected ID. Coordinates have arbitrary units. The result carries the actual `method`, `settings`, and optional `fallback_reason`. |
| `AnalysisResult` | `dataset_id`, `schema_version`, `duplicates`, counts, posted and received timelines, `embeddings` manifest, `topics`, and `projection`. The last three are null when vectors were omitted. The `collection` summary preserves scope, collected and reported counts, status, collection date, provenance, problems, and source links. |

`Dataset.fingerprint()` identifies the original collection and its metadata,
independently of comment order. The exported `dataset_fingerprint` and
`analysis_fingerprint` carry format versions. The analysis fingerprint covers
the source, algorithm versions and settings, normalized embedding arrays,
and topic and projection outputs. Numerical differences between runtimes can
produce different analysis fingerprints for the same source. Compare source
fingerprints and use numeric tolerances when checking cross-runtime parity.

`comments_from_csv` loads downloader CSV files with support for large fields. `comments_from_rows` reads downloader `commentId`, `comment`, `postedDate`, `receiveDate`, `docketId`, `commentOnDocumentId`, `commentOn`, and attachment metadata. A parsed attachment list takes precedence over a reported count. Empty date attributes become null. A count of zero means known zero. Availability may be unknown even when a source has text. Source relationships use the public document ID and the internal object ID separately.

IDs sort lexicographically by Python string order unless a score or size is specified. Exact variant IDs hash the original UTF-8 string, repeated group IDs hash the normalized representative text and its quantity expressions, and topic IDs hash the sorted distinct member IDs. IDs are stable for the same inputs and settings across input order. Editing texts or changing group representatives or topic membership can change derived IDs. Groups sort by decreasing submission size and topics by decreasing distinct-message size, with ID ties. Source IDs are the joins back to originals.

Passage and search offsets are zero-based, half-open Unicode code-point offsets into the original unnormalized text. Convert them to UTF-16 code units before slicing a JavaScript string. The analyst/worker should transfer contiguous float32 matrices in manifest row order, using a little-endian buffer at a byte boundary. Shapes are `[row_count, dimensions]`, with passage order by variant then start/end and document rows by `document_variant_ids`. Manifest JSON omits matrices. A passage can be partially indexed by supplying only the available windows. Retain the original source text and passage manifest to identify indexed spans. `indexed_record_ids` denotes at least one indexed passage.

Invalid IDs, date formats, dimensions, offsets and settings raise `ValueError`. FTS syntax errors raise `SearchQueryError`. SQLite builds lacking FTS5 raise `RuntimeError` when constructing an index. A valid empty dataset yields zero counts and an explicit unknown-date bin. Missing embeddings and density noise appear as null topic assignments. Search with no matches returns an empty hit array.

## Algorithms and filtering

- **Repeated text.** NFC, case folding and whitespace consolidation preserve the original and keep negation. Exact texts with matching normalized text and quantity expressions are grouped before seeded MinHash/LSH. Default near-matches use word trigrams and verified Jaccard ≥0.85 against a fixed representative. Near-matches must also agree on recognized quantity expressions and the local context of stance and negation markers. The quantity check preserves decimals, ranges, signs, comparison operators, and common units. Texts below 20 words use exact matching only. These checks favor precision and cannot establish that two texts express the same position. The most frequent viable exact original is used first, with stable ID ties. Groups describe similar wording.
- **Topics.** HDBSCAN defaults to five messages per cluster and three samples for core distance. It fits one text representative per group and each other eligible message with a vector. Optional PCA input and seeded MiniBatch K-means with minimum-fit rejection are available for benchmarking. Aggregate unigram/bigram class TF-IDF labels each cluster and nearest-to-centroid original messages serve as representatives. Map projection is independent.
- **Projection.** UMAP uses cosine distance, 15 neighbors, minimum distance 0.1 and seed 42. It clamps neighbors to fit the dataset. Small sets or unavailable native UMAP yield named PCA fallback results. A `ProjectionProvider` can supply alternate coordinates. Filter points by source assignment or membership without fitting again.

`Selection` intersects categories, with OR among values in a category. `None` for a filter means unrestricted, an empty sequence matches nothing, and null inside a sequence matches missing document IDs or unassigned group/topic IDs. Group and topic filters and breakdowns require assignments covering the input records. Date ranges include the start and exclude the end, after converting aware timestamps to UTC. Naive timestamps are treated as UTC. Weeks start on Monday. Date filters choose posted or received dates; unknown dates are selectable explicitly. `has_attachments=False` matches known-zero records. A positive count or a known attachment URL matches the positive filter.

A distinct message is one repeated group with any eligible selected member plus each selected ungrouped text record. Repeat share uses repeated membership over selected inline-text records, including representatives. Collection and activity counts include records with null text. Repeated status does not change when a single member remains after filtering. Attachment record counts, known link details and unknown attachment counts remain separate from text eligibility.

Timeline and breakdown share mode divides submissions by the selected submission count and distinct messages by the selected distinct-message count; a zero denominator gives null. Occupied calendar bins are followed by an explicit unknown-date bucket. A timeline can stack by group, topic or document with globally aligned top categories and an Other stack. Shares inside a stack use its date bin’s denominators. Distinct-message counts can overlap across bins/documents when a group has members in multiple categories. The Other bucket deduplicates across all its selected members. Unknown/unassigned uses `key=null, other=false`; Other uses `other=true`.
Keep a `StatisticsIndex(comments, duplicates=duplicates, topics=assignments)` for
repeated filtering and aggregation. Its `select`, `summarize`, `breakdown`, and `timeline`
methods accept a `Selection` and share the validated source records. The most recently used
selection is reused across operations. Pass `sparse=True` to `compute_submission_timeline`
or `StatisticsIndex.timeline` for high-cardinality stacks. Each date bin
contains only its occupied categories, in the same relative order and with the same counts and
shares as the dense output. A missing category has zero submissions. Treat its share as null
when the corresponding date-bin denominator is zero.

## Search contract

`SearchIndex.query` returns ranked hits and selected, lexical-eligible and semantic-eligible record counts. `keyword` uses FTS5 BM25. Default `phrase` applies Unicode tokenization and accent folding. `fts` accepts FTS5 syntax including `AND`, `OR`, `NOT` and quoted phrases. `literal` scans case-insensitive original substrings, including punctuation. [FTS5 query syntax](https://www.sqlite.org/fts5.html#full_text_query_syntax)

`semantic` uses exact cosine over normalized float32 passage vectors with a caller-supplied query vector. `smart` applies reciprocal rank fusion with default constant 60 and up to 100 candidates per branch, expanded for a larger result limit. A smart query without a vector uses the lexical branch. Scores express rank or similarity, with no probability interpretation.

Selection occurs before candidate truncation. Each branch keeps the best passage or lexical match per comment or group. Score ties rank by record ID. `collapse_groups=True` can combine evidence ranks from different eligible members of a group. The result’s `record_id` and `evidence` come from the stronger-ranked branch, with lexical evidence winning ties. `evidence` contains the actual source snippet and character range with a match span or a passage ID. `group_size` is the full analysis group size. `collapse_groups=False` yields separate records. Search returns top-k ranked candidates; use the untruncated selection set for exhaustive counts.

## Phase 2 and 3 integration

Use the same contract and fixture for UI development. The reference browser spike sends stage messages from a dedicated worker and exercises the actual wheel, a WASM embedding model, and a JS UMAP adapter under Chromium. The Python APIs do not own worker scheduling or persistence. The production interface still needs browser tokenizer offset parity, transferable buffers, persistent caches, bounded worker queues, cancellation messages, and larger-corpus/device validation. Review changes to this boundary before locking a second implementation.

[Compatibility spike and reproduction commands](analytics-validation.md)
