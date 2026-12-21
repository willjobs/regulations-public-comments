# Public Comment Explorer launch

The Explorer is a static Svelte application. The existing GitHub Pages workflow publishes the Explorer at the project root and the documentation under `docs/`. The Explorer header links to the documentation. Existing guide and API reference URLs continue to work. A single Pages artifact contains the site, the wheel built from the checked-out commit, the pinned Pyodide and MiniLM runtime, and the approved snapshot when configured. The application serves these assets from the Pages origin and uses no backend or custom cross-origin isolation headers.

## Prepare and approve a public example

Use Python 3.13 and set `REGULATIONS_GOV_API_KEY` in the local environment. Run these commands manually from the repository root. Choose a fresh output filename for each regeneration.

```sh
uv sync --locked --extra analytics --extra inference --extra projection --python 3.13
uv run --no-sync python -m regulations_public_comments.analytics.setup_model --directory build/explorer-model
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 NUMBA_NUM_THREADS=1 uv run --no-sync \
  python scripts/prepare_explorer_snapshot.py EPA-HQ-OAR-2022-0829-0001 \
  build/example-candidate.json --title 'Vehicle emissions standards public comments' \
  --limit 250 --model-dir build/explorer-model
```

The candidate covers one document in the EPA's 2027-and-later light- and medium-duty vehicle emissions docket. The collector visits up to 250 public comment details in API traversal order, plus one to detect truncation. Interpret the results within this document and the stated collection limit. The snapshot records the collection date, scope, exclusions, MiniLM revision, analysis fingerprint, and topic and projection seeds. Counts use the included records. The collector excludes records flagged as withdrawn or matching basic email and phone patterns. It retains attachment counts and official source links and uses original inline text for analysis. It omits author and organization fields and skips attachment downloads. [Official docket](https://www.regulations.gov/docket/EPA-HQ-OAR-2022-0829) · [Official source document](https://www.regulations.gov/document/EPA-HQ-OAR-2022-0829-0001)

Review the entire candidate before publication. Check scope, source IDs, repeat groups and topic labels, and manually inspect inline text for sensitive information and records since withdrawn. The contact pattern check is partial. If the collection changes or a record needs to be removed, regenerate and review a fresh candidate. The native preparation computes embeddings, repeat groups, topics and coordinates. The static snapshot includes original inline text, group memberships, topic assignments and coordinates. It omits vectors and the search index. On opening the example, browsing and exact search run directly on the precomputed data. A visitor can enable Smart search to load the worker, model, and an in-memory index on demand. This preserves the published map and assignment IDs.

Keep candidates in the ignored `build/` directory. Never add corpus files or key material to a branch. Any approved static JSON is public and copies may remain in browser or search-engine caches after removal. Publish one approved snapshot at a time. To retire the example, clear both deployment variables below, redeploy the synthetic preview, and verify that `example.json` is gone. Remove the approved staging copy when it is no longer needed.

## Publish with GitHub Pages

1. Confirm **Settings → Pages → Build and deployment → Source** is **GitHub Actions**. The repository already used this source when checked during Phase 4.
2. For the initial real example, make only the approved JSON available at a temporary HTTPS URL that GitHub Actions can fetch. Set repository Actions variables `EXPLORER_SNAPSHOT_URL` to that URL and `EXPLORER_SNAPSHOT_SHA256` to the lowercase checksum from `sha256sum` for the reviewed file. The workflow checks the digest, the 5 MB file limit, and schema version 1 before upload. With both variables unset, the Explorer uses its clearly labeled synthetic example. With either variable malformed, the source unavailable, or validation failing, the Pages build fails.
3. Merge the reviewed release change or dispatch **Documentation and Explorer Pages** from `master`. Check the `github-pages` deployment status and open the Explorer at the project root. Follow **Documentation** and check that the documentation links back to the Explorer.
4. Once the new snapshot is published, point `EXPLORER_SNAPSHOT_URL` at its own HTTPS `example.json` URL and keep the same digest for subsequent code-only builds. For a refresh, repeat approval, stage the new file, and update both variables before dispatching. Retain the original staging file until the deployment and reuse path have been verified.

A private Regulations.gov key belongs only in the local preparation environment. The Pages workflow consumes the approved file without a collection key. Pull request builds use the synthetic example. The Explorer bundle was about 83 MiB uncompressed locally, within the 1 GB Pages site limit. GitHub also documents a 10-minute Pages deployment timeout and a soft 100 GB monthly bandwidth limit. [GitHub Pages limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits)

## Verify a production build

From the repository root, stage a reviewed candidate locally with `install -D -m 600 build/example-candidate.json web/public/example.json`. To run the same probe with synthetic data, use `web/tests/fixtures/snapshot.json` as the source file. From `web/`, run `EXPLORER_TEST_SNAPSHOT=1 npm run test:e2e -- --grep 'published snapshot'`. Remove the staged `public/example.json` and `dist/example.json` after verification and rebuild before serving the synthetic preview. Set `EXPLORER_BROWSER` to `chromium`, `firefox`, or `webkit` and install the corresponding Playwright browser and system dependencies.

For a deployed probe, set `EXPLORER_BASE_URL` to the Explorer's HTTPS URL including its trailing slash. Run only the matching opt-in probe so development fixtures are not expected on the live site.

```sh
EXPLORER_BASE_URL="$EXPLORER_URL" EXPLORER_TEST_SNAPSHOT=1 \
  npm run test:e2e -- --grep 'published snapshot'
EXPLORER_BASE_URL="$EXPLORER_URL" EXPLORER_LIVE=1 \
  npm run test:e2e -- --grep 'opt-in live'
```

Check that the deployed example opens and lists original records without an API key. Follow an official link, open a repeat group, inspect a topic in the map and list, search an exact phrase, clear the filters and export a subset on desktop and mobile. The live API probe resolves one source and collects one comment with the public demo key when the browser supports WebAssembly JSPI. Verify personal-key entry through the browser's API connection controls with **Remember API key on this device** unchecked. CI exercises 429 recovery with a mocked API response.

## Phase 4 results

The private candidate was collected on 2026-12-21. It contains 173 public submissions after excluding one record flagged as withdrawn and two records matching contact patterns. It has one 21-submission repeat group, two topic clusters, and 153 UMAP points from 300 embedded passages. On Linux x86-64 with an AMD EPYC 9V74 and a two-CPU quota, collection took 38.6 seconds, native MiniLM initialization and embedding took 13.6 seconds, and native analysis with UMAP took 10.2 seconds. Numeric and JIT worker thread limits were one. The staged snapshot is 319,097 bytes.

The local Python 3.13.5 suite with optional analytics, inference and projection dependencies passed 259 offline tests at 95.97% branch-aware coverage. Ruff, mypy and generated reference checks passed. Existing CI covers Linux Python 3.11–3.14 and Windows Python 3.13 for the package. Python 3.15 is outside the current package range. [Phase 1 analytics validation](analytics-validation.md)

| Check | Result |
| --- | --- |
| Production build under a local repository subpath | Chromium 156 and Firefox 162 each passed six baseline Playwright tests. They covered synchronized filters, original records and downloads, wheel loading, mocked key rejection and 429, persisted restart, mobile imports, MiniLM, projection, and cancellation. |
| Frontend unit and component tests | 13 Vitest tests passed. |
| WebKit | Playwright WebKit 27.2 installed locally, but missing system libraries prevented launch. The CI matrix installs browser dependencies and includes WebKit. Native Safari awaits verification. |
| Bounded live API use | The opt-in `DEMO_KEY` test passed on Chromium on localhost. It resolved one public document and collected one comment. A separate personal-key validation passed with persistence disabled. A live 429 and production-origin CORS await verification. |
| Large JSON import and export | Chromium imported 10,000 synthetic records in 1,358 ms and downloaded 8,597,782 bytes in 237 ms after import. The probe blocked runtime assets and checked the downloaded record count and final record. Figures describe this JSON workload. |

Before this change, the project root served the existing Pages documentation over HTTPS. The Explorer and its new links await deployment. The official source document returned HTTP 403 to a direct webpage probe. The Regulations.gov API returned its document metadata and comment details, and private staging succeeded. The example awaits publication approval. The first Pages deployment and production-origin snapshot, wheel and API checks remain pending.

A timed usability session with a first-time visitor and a dedicated accessibility audit remain unverified.

### Synthetic worker workloads

The existing harness ran with the branch wheel, Pyodide 0.28.3 and Chromium 156.0.8078.79 on the same Linux Cloud host with a two-CPU quota and an 8 GiB memory limit. Values are warm p50 / p95 in milliseconds. The search benchmark uses pre-supplied vectors and excludes model inference and rendering. [Workload configuration](../scripts/analytics_spike/workloads.json)

| Records / indexed passages | Exact keyword, all | Semantic, 90% selected | Hybrid, 90% selected | Worker startup | Peak WASM / renderer RSS |
| --- | --- | --- | --- | --- | --- |
| 1,000 / 968 | 1.6 / 2.8 | 2.0 / 2.2 | 3.5 / 6.3 | 9.5 s | 157 / 670 MiB |
| 10,000 / 15,542 | 14.0 / 36.7 | 13.3 / 15.6 | 28.2 / 53.4 | 9.4 s | 258 / 759 MiB |
| 50,000 / 73,404 | 48.0 / 61.7 | 52.5 / 57.3 | 102.9 / 332.8 | 11.0 s | 571 / 1,081 MiB |

The harness recorded zero main-thread tasks of at least 50 ms while its worker ran. Topic fitting on 500 supplied vectors took 0.87–1.21 seconds and PCA took 0.19–0.41 seconds. Renderer RSS is sampled and can include shared memory. Some cases overlapped other validation jobs on this host. The existing auto-start cap stays at 500 records and 500,000 source characters. Above that threshold the site offers semantic analysis explicitly, and imports remain browsable with exact search if the runtime is unavailable. The harness sizes characterize the Python worker with supplied embeddings. They do not establish that those sizes are viable for browser model inference, collection or export on every device.
