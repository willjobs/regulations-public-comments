# Public Comment Explorer

Explore one Regulations.gov docket, document, or local dataset in a static Svelte workspace. The five views share filters and link back to original submissions. A key-free example opens with precomputed groups and topics. Local builds use a fictional drinking-water collection by default. See the [launch guide](../docs/explorer-launch.md) for the public snapshot, deployment, and verification.

## Build and test

Use Node 24, Python 3.13, `uv`, and `curl`.

```sh
cd web
ONNXRUNTIME_NODE_INSTALL_CUDA=skip npm ci
npm run lint
npm run format:check
npm run check
npm test
npx playwright install chromium
npm run test:e2e
npm run build
```

The dev and production build commands build the repository's Python wheel and prepare the locked browser assets under `public/runtime/`. The first build needs access to the npm and Python registries, jsDelivr's pinned Pyodide catalog, and the pinned Hugging Face model revision. The static output is in `dist/`. Serve it over HTTPS or loopback and use a URL ending in `/` when mounting it at a subpath. Pyodide, the model and its ONNX runtime are served alongside the app. The opening UI and synthetic example load without them. There is no service backend or cross-origin isolation requirement.

Run `npm run dev` for interactive development or `npm run preview` to serve the production build locally. To prepare the runtime without starting Vite, run `npm run prepare:runtime`. If you switch branches and the wheel build finds multiple wheels, remove the generated repository-root `build/explorer-wheel/` directory and build again.

Playwright serves the production build at `/regulations-public-comments/`. To test another engine, install `firefox` or `webkit` with `npx playwright install --with-deps <engine>` and run `EXPLORER_BROWSER=<engine> npm run test:e2e`. Set `EXPLORER_CHROMIUM` to use an existing Chromium executable and `EXPLORER_SCREENSHOTS` to an absolute output directory to save captures. The default tests intercept API requests with synthetic responses. To opt into one real lookup and one bounded collection with the public demo key, run `EXPLORER_LIVE=1 npm run test:e2e -- --grep 'opt-in live'`. Set `EXPLORER_LIVE_DOCUMENT` to a public document with at least one visible comment if needed.

To reproduce the 10,000-record JSON import and export check with the analysis runtime blocked, run `EXPLORER_TEST_LARGE=1 npm run test:e2e -- --grep 'opt-in large'`. For the staged snapshot and Pages-origin probes, use the [launch guide](../docs/explorer-launch.md#verify-a-production-build).

## Explore an example

The Explorer is the Pages home page. **About** in the header opens a short page for visitors, which links to the generated package guides. [Hosted Explorer](https://willjobs.com/regulations-public-comments/) · [Hosted documentation](https://willjobs.com/regulations-public-comments/docs/)

Open the key-free example and start in **Overview** to see comment volume and repeated wording over time. In **Repeated wording**, select a group to compare its representative text with its comments. Use **Topics** to browse the map or topic list, and **Comments** to search the available text, open official links, or export records. Filters follow you between views and can be cleared individually or together.

Use **Share** in the dataset header to copy a link to the current view, filters, chart settings, and search. Recipients can open a matching saved collection or download the records from Regulations.gov. The Explorer flags record differences that may affect linked selections. To share the records themselves, download JSON and send the file for the recipient to import.

Published snapshots show their source, collection date and coverage under **About this dataset** on the Overview tab.
Featured analyses join the text of public attachments to the submitted text and say how many attachments could not be read, such as scanned images. See [attachments in the library](../docs/explorer-launch.md#attachments). Use the [attachment download examples](../docs/examples.md#how-do-i-download-comment-attachments) to save the files yourself. Browsing, exact search and export work without the Python runtime. **Enable Smart search** loads the local model and builds a search index in the browser.

## Data and recovery

The Explorer checks saved collections at most once every 24 hours. For a collection from the Mirrulations archive it compares the archive's file list with the one read at load time, which needs no key. For a collection from Regulations.gov it compares comment counts and modification dates from the API. **Updates available** indicates that the check found a change, and **Refresh data** replaces the saved collection after the download succeeds. Local file imports remain available through Back and Forward in the same tab. Reopen the file to restore an import after a reload.

- The guide opens only when requested, from **New to public comments?** or **How it works**. The home page box accepts a topic, ID or URL. See [Finding a docket](../docs/explorer-launch.md#opening-a-discussion). Published snapshots show their document scope and source total when available.
- Opening a docket or document looks first at the published analyses, then at the [Mirrulations archive](https://registry.opendata.aws/mirrulations/), a public S3 copy of Regulations.gov, and only then at the official API. When the archive has the record, no request goes to Regulations.gov and no key is needed. See [Loading from the archive](#loading-from-the-archive).
- When the archive lacks a docket, **Preview a few comments** loads up to four records from Regulations.gov and uses at most eight collection requests without a personal key. A preview can end before four records are loaded. This preview is kept for dockets the archive does not have yet, where it is the only way to read a comment without a key. Use **Collect comments** with a personal key to choose a larger limit and an optional posted-date cutoff. The app shows the loaded count and the API-reported public record count for a document when available.
- Get a personal key from GSA and validate it in the API connection controls. A message confirms for a few seconds that the key works, and the key stays in the box, hidden until you choose to show it. It is kept in memory unless you opt into remembering it on this device. A remembered key is stored by this browser origin and cleared when you disconnect. Changing or disconnecting the key pauses active collection so it can resume with the current connection. Collection requests send the key as a header to the official API, with redirects and cookies disabled. [GSA API registration](https://open.gsa.gov/api/regulationsgov/)
- Paused or interrupted collections can resume in the current tab. If the API rate-limits a request, retry when the API is available. If comment details are unavailable, the app reports how many were skipped. Opt into **Keep collection progress on this device** (under **Options** on the load form) to keep one IndexedDB checkpoint across reloads. If saving fails, resume is available in the current tab and can retry the save. The worker rediscovers documents and headers and reuses saved details, including earlier copies of records that disappear on restart. This can consume additional API requests and reflects a changing docket. **Clear saved collection** removes the persisted rows, checkpoint, and cached embeddings. The saved key has separate controls.
- Import the downloader's CSV, compatible bulk CSV, JSON row arrays, JSON:API comment resources, or Phase 1 schema 1.0 datasets. Duplicate IDs merge populated fields and missing IDs are reported. Withdrawal flags, attachment counts, and available official links remain visible. Browser imports and live browser collection use the text already in those records. They show available attachment references and counts.
- Export all loaded records, the shared selection, or the current search results as CSV or JSON. Search exports follow the returned order and identify the search scope. Smart search returns at most 100 ranked comments. Exports include available analytical IDs and provenance. Explorer exports preserve partial status and withdrawal flags on reimport. CSV escapes spreadsheet formulas, while JSON preserves original text. Files are encoded in a worker. CSV uses the wheel's writer when the Python worker is ready, with a local worker fallback.

## Loading from the archive

When the archive has a docket, **Load comments from** offers the Mirrulations archive, which is the default, and Regulations.gov, which needs a personal key.

With the archive selected, **Load comments** reads its JSON files directly in the browser, with no key, Python worker or JSPI. The default limit is 500 records and the maximum is 100,000. A docket within the limit loads in full. For a larger one, **Load all comments** shows a time estimate at about 40 files a second, and a typed limit over 500 asks for confirmation. After a partial load, **Load 500 more** and **Load all** continue the same sample from where it stopped. A shared link then carries the new limit. **Get latest comments for this document** on a published analysis also uses the archive when it has the document.

- Comments are read in the order of the SHA-256 digest of their IDs, so a partial load is a random sample and the order stays the same on resume and in shared links. Shared links carry `via=mirror`. Links and saved collections without it use the official API.
- Where the archive holds several copies of a comment, the newest modification wins and a tie goes to a withdrawn copy. Withdrawn comments are left out and counted.
- A document's comments are those that name it as their parent, or its internal object ID when no parent is named. The whole docket may need to be read to find them.
- A file that cannot be read after retries is skipped and counted, as are comments the archive marks `_UNAVAILABLE`. Loading stops when many files fail, and can be resumed.
- Resuming or loading more after the archive has changed also reads comments that were added behind the saved position.
- The archive can lag behind Regulations.gov, so it may miss new comments or still show changed or withdrawn ones. The dataset shows when the archive was last updated, from the date of its newest file. It has no official docket summary.
- Cite the source as the [Mirrulations](https://registry.opendata.aws/mirrulations/) archive of Regulations.gov.

### Checking against Regulations.gov

With a personal key, **Check against Regulations.gov** lists the API's comment headers for the docket or document, using the package's downloader, and requests details only for comments that are missing or were modified after the loaded copy. A personal key allows about 1,000 requests an hour.

The documents are listed first. Comment headers take at least one request per document, so when the estimate is over 20 requests the check asks before going on. More than five detail requests also need confirmation.

Comments that the API marks withdrawn, or no longer lists on their document, are removed. A document for which the API lists no comments at all is treated as unchecked, and its loaded comments stay. When removals exceed both five comments and 2% of the collection, the check asks first, and comments that are no longer listed can be kept. The result shows for a few seconds and then stays under **About this dataset**.

A random sample gains only the new comments that fall in the part of the sample order already read. The collection changes only when the whole check succeeds. A retry reuses details already fetched while the page stays open, but lists the headers again. After **Load more** or **Load all**, the dataset says that only some comments were checked, until the next check. **Refresh data** reloads from the archive and drops the results of a check. The check needs JSPI.

`src/mirror.ts` holds the parsing, ordering and fetching. The synthetic `../tests/fixtures/mirror_archive.json` is shared with the Python parser's tests.

## Integration

`src/worker/protocol.ts` specifies the versioned jobs, progress, and replies. The acquisition and analysis clients own independent workers, and dataset switches close the old analysis worker. The browser adapter mounts a redirect-safe Fetch transport into the existing downloader through Requests. Otherwise the wheel owns requests preparation, API validation, pagination, deduplication, and error handling. Live acquisition requires WebAssembly JavaScript Promise Integration (JSPI). Import and analytics do not use JSPI.

`src/worker/bridge.py` adapts records to Phase 1 comments and uses Python statistics, duplicate grouping, SQLite FTS5, NumPy hybrid retrieval and topic clustering. Exact search uses the package's literal mode. Keyword expressions support FTS5 phrase and Boolean syntax. Inference uses Transformers.js 3.7.2, quantized MiniLM and single-threaded ONNX WASM. It embeds distinct original text using 256-token windows with 32-token overlap. Long passages are mapped back to Unicode source spans with token sequence validation. Variants whose offsets cannot be established remain searchable by keyword. With local collection storage enabled, the browser can reuse a versioned embedding buffer for the same text variants and model.

Projection uses `umap-js` 1.4.0 for 4–500 fitted messages and Python PCA outside that range or if UMAP fails. Topic assignments come from Python and remain fixed when filters change. The app starts grouping and keyword indexing for resumed partial collections and offers a separate action for Smart search and topics. For imports and finished collection runs, semantic work starts automatically for at most 500 records and 500,000 source characters. Larger datasets also offer a separate action. The browser adapter caps embedding work at 10,000 passages. These are conservative product limits informed by Phase 1's tested workloads.

Stopping a worker terminates synchronous work. When stopping a semantic run, the site rebuilds the lightweight index and grouping so browsing and keyword search remain available. The site can also browse and search imported text locally while Python initializes or if initialization fails. Restart analysis to retry Python initialization. [Phase 1 validation](../docs/analytics-validation.md)

## Local verification measurements

The Phase 1 harness was rerun with the current wheel and pinned model on headless Chromium 156. Fixed supplied-vector analytics matched native Python. MiniLM cosine similarity was 1.0000 and 0.9999 for the two comparison inputs (minimum 0.995). On 10,000 supplied passages, warm p95 was 19.6 ms for keyword retrieval and 21.8 ms for hybrid retrieval, excluding query inference and rendering. In the separate 1,000-record workload, the sampled peak renderer RSS was approximately 655 MiB and Python WASM capacity peaked at approximately 149 MiB. That worker's startup took 16.9 seconds. See the launch results for production-bundle browser checks and the synthetic UI export workload. [Phase 4 results](../docs/explorer-launch.md#phase-4-results)

The homepage reads optional `discovery.json` and `featured.json` files relative to the
Explorer base URL. Use synthetic fixtures for local UI testing. Featured assets load
individually on demand and the loader verifies the manifest checksum before opening them.
See [Discovery refresh and featured analyses](../docs/explorer-launch.md#discovery-refresh-and-featured-analyses)
for feed generation and recovery, and [Library](../docs/explorer-launch.md#library) for how featured analyses are
chosen, built weekly, added and rolled back. The daily feed supplies the recent
docket highlights only, ranked by recent and emerging comment activity. It publishes no featured analyses.

The home page shows one featured analysis and a grid of all of them, whose titles also work in a new tab.
Past eight, the grid can be filtered and expanded. Only the featured snapshot is downloaded.

A snapshot may carry `fullAnalysis`, exact totals over every comment on a document, while its records are a
random sample to read. Unfiltered views lead with those totals. Filters and search work on the records and
are labelled as sampled. `src/snapshot.ts` defines the accepted shape and `tests/fixtures/full.ts` has a
synthetic example.
Highlight rows always open inside Explorer and say when there is no analysis yet. **Get latest comments for
this document**, under **About this dataset**, loads from the archive without a key, or collects from Regulations.gov with a personal key. The home page offers the
synthetic example when discovery and featured analyses are unavailable or empty.

Overview quotes comments that mention personal experience, chosen by a fixed rule in the browser
(`src/quotes.ts`). Sentences that name a town or street address or state an age are left out. Topics are named with one or two phrases from
their comments, or with a sentence in quotation marks when many of the comments share one
(`analytics/_topic_names.py`). Topics that no phrase sets apart, and snapshots without names, use keywords (`src/topic-labels.ts`). Neither uses a
language model, and neither describes opinion. An open wording group reports identical submissions and
the differences among the rest. **Copy quote with citation** and **Surprise me** are available for comments.

In Topics, open **Map tools**, choose **Select area**, and drag a rectangle. **View selected
comments** opens every submission represented by those points, within your other active
filters. Clear the **Topic map area** filter to return to the broader selection.
