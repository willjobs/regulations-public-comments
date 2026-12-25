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

## Discovery refresh and featured analyses

The Pages workflow refreshes discovery daily at 13:24 UTC. To refresh immediately, dispatch
**Documentation and Explorer Pages** on `master` with **Refresh the Regulations.gov discovery
feed** enabled. Configure the repository secret `REGULATIONS_GOV_API_KEY`.
`EXPLORER_DISCOVERY_REQUESTS` and `EXPLORER_DISCOVERY_SECONDS` default to 600 requests,
including retries, and 1,500 seconds of collection and analysis. The workflow leaves time for
upload and deploy. A code-only build restores the latest available verified feed.

Recent docket highlights considers up to 40 source documents from recent proposed
rules, recent submissions, and retained candidates. Active ranks
by records posted in the latest seven completed UTC days. Emerging compares the
preceding seven days and requires at least 25 recent records and an increase of 15.
The 30-day daily count series is recalculated to reflect source corrections.

Featured analysis checks four source documents from 2026 dockets at APHIS, BLM, ICE,
and NOAA. Each document had at least 5,000 posted comments when selected. Each run lists
every comment header on a document and takes the 500 whose comment IDs have the smallest
SHA-256 digests. This is a uniform random sample that stays mostly the same as comments
arrive. A document whose listing does not match its published total is skipped for that run.
Published totals can be lower than 500 after withdrawal and contact filtering. Discovery
reuses details whose API revisions match and resumes unfinished samples from the checkpoint.
Large-document samples are excluded from the corpus-wide repeat and diversity rankings.
Snapshots made before this method took the first comments from five posting-date windows.
The site labels them and draws no date conclusions from them.

Request cost per run is about one list request for every 250 comments on each featured
document (roughly 135 for the four documents at 33,359 comments), one count request and
up to two status requests per document, the agency summary lookup, and one detail request
for each sampled comment that is new or changed. A cold sample needs about 500 detail
requests. A sampled comment whose detail is gone (HTTP 404 or 410) is replaced by the next comment in
digest order, so the sample stays at 500 and reproducible. One run replaces at most 10 newly missing
comments on each document. The checkpoint remembers them and asks again after seven days, or sooner if
the listing shows a change. Rate limits, server errors, timeouts and an exhausted budget are never
substituted. They leave the sample incomplete for a later run.

Repeated messages divides the number of records in verified repeat groups, including
representatives, by all records with analyzable comment or attachment text. The minimum is 100 analyzable
records. Diverse discussions uses the effective number of assigned themes on distinct
representatives, with a minimum of 50 distinct messages, two assigned themes, and at least
half of distinct messages assigned. These are measures of textual participation. Each feed
entry exposes the collection scope and measurement date, with incomplete scopes ineligible
for text rankings. The topic score measures the balance of assigned themes. It carries no
claim about opinion or submitter diversity.

### Opening a discussion

The guide opens only when requested, from **New to public comments?** or **How it works**.

The home page box accepts a topic, a docket or document ID, or a Regulations.gov URL. IDs and URLs open
directly. Words are matched in the browser against published analyses and the discovery feed as they are
typed. Submitting sends one request to the official `/v4/documents` search for proposed rules, rules and
notices, with 25 results grouped to one per docket. The key travels in the `X-Api-Key` header: the
visitor's own key, or `DEMO_KEY`, whose small shared allowance is easily used up. Results are cached for
the visit, and Back returns to the search without sending it again. A rejected key is reported as such. Typing,
browsing and opening snapshots send no Regulations.gov request. You can explicitly
preview up to four comments of an unpublished document without a personal key. The preview can stop
earlier if it reaches its request limit.

Featured analyses and highlight rows with a published snapshot open on Overview from precomputed
analytics, without an API key or browser collection. Other highlight rows open the document lookup inside
Explorer. **Get latest comments for this document**, under **About this dataset**, uses a personal key to
fetch current records. The home page shows the synthetic example when real discovery and featured entries
are unavailable. Existing links still work.

The Share dialog gives `analyses/<id>/` for an unchanged Overview of a featured snapshot. That static
page carries the analysis title and description for link previews and forwards to the app. Links to any
other view keep their full query string.

### Automatic featured analyses

The daily workflow prepares featured analyses for the curated documents using the
existing `REGULATIONS_GOV_API_KEY` repository secret. Each snapshot identifies the
sample size and the full document count. Where the API provides them, it also records the
agency's summary, the comment deadline and any later rule in the docket. Exact daily posted
counts for the whole document are included. Posting dates show when the agency published
comments, not when people submitted them. Preparation applies the existing withdrawal
and email/phone pattern filters, omits submitter fields and attachment URLs, and
publishes snapshots with analyzable text and a usable PCA map. The filters are partial.
Published comment and attachment text can contain personal information, and older
copies may remain cached after replacement or removal.

The scheduled refresh downloads advertised public comment attachment files from the
[Mirrulations archive](https://registry.opendata.aws/mirrulations/) without an API key.
See the [attachment download examples and Mirrulations citation](examples.md#how-do-i-download-comment-attachments)
for the mirror's file layout, a command to save one file, and a docket-level download.
It revisits earlier comments as well as new ones. Each comment's analysis input is its
submitted text followed by the extracted body of each available attachment. Where one
attachment has several formats, extraction stops at the first variant with usable text.
The original submitted text stays in the checkpoint. Both discovery rankings and
featured snapshots use the combined input.

The workflow extracts selectable text from PDF, DOCX, DOC, RTF and plain-text files.
Scans and unsupported formats do not contribute text. Downloads are bounded by the
refresh time budget and a 25 MiB per-file limit, and extraction keeps up to 40,000
characters per file. Word extraction omits directly hidden runs and skips files with
hidden styles or paragraph-level hiding. It handles malformed files individually.
The refresh retries missing, stale, or interrupted transfers and revalidates successful
mirror objects weekly. The checkpoint remembers the last attempted attachment, so
a time-limited refresh resumes farther through the selected comments before wrapping.
When source and mirror modification times are available, it
waits for the mirror to catch up before caching the attachment.

The raw files are temporary. Before saving up to 24 MiB of extracted text in the
checkpoint, the workflow replaces detected email addresses and phone numbers in
attachment bodies with `[email]` or `[phone number]`. The remaining text is available for
analysis. The existing contact filter still applies to submitted inline text.
Previously screened attachments become eligible again on subsequent refreshes.
Before uploading a checkpoint, the workflow checks the redacted text and verifies
the restore size limits. The site stages the aggregate
feed and eligible featured snapshots.

Featured preparation uses the checkpoint and makes no extra API requests. It reuses
unchanged snapshots and any matching passage vectors. When a new snapshot cannot be prepared, for
example while a sample is being backfilled or when a listing does not match, the earlier one stays on
the site with its own snapshot date. An earlier snapshot is kept for at most 14 days after it was last
prepared or confirmed unchanged. It is dropped sooner if a successful listing no longer includes one of
its comments, if the checkpoint marks one withdrawn, or if the document falls below 5,000 comments or
leaves the curated list. New snapshots take places before kept ones. Code-only deployments can
reuse a verified package for up to 14 days. The Pages build checks each snapshot hash
and metadata before staging. New snapshots appear as backfills complete. A run
with no eligible snapshots leaves the discovery feed and example available.

No per-snapshot review, file hosting, or Actions variable is needed for automatic
featured analyses, and only these have `analyses/<id>/` preview pages. The legacy
`EXPLORER_FEATURED_SNAPSHOTS` variable remains a fallback
when the workflow has no automatic package. The separate single-example configuration
still works.

**Explore the analysis** opens precomputed views without a key. **Get latest comments for this document**
opens collection for the same document, requires the visitor’s personal key, and attempts
the full public inventory up to the browser’s 100,000-record limit. The collection starts
from the source because featured snapshots can omit records. Local progress can
be kept and resumed using the existing collection controls. Use **Download comments** for
CSV or JSON of the records currently loaded.

### Rolling out random sampling

The first refresh with this method removes checkpointed details that are outside the new
sample. A new snapshot is published only when all of its sampled details are present, so
each featured analysis keeps showing its earlier snapshot until the backfill finishes,
subject to the limits above. At the default 600-request budget, expect at least four or five
runs. Daily runs finish well inside 14 days. To shorten the wait, dispatch the refresh
manually, leaving at least an hour between runs to stay within the API's hourly limit.
Earlier snapshots are labelled as older samples and draw no date conclusions. Unchanged
snapshots are reused, so topic examples appear only in snapshots prepared after this change.

### Recovery

The workflow uploads `explorer-discovery-v1` before Pages deployment. It restores from
completed `master` runs of this workflow, including runs where the later Pages deployment
failed. Artifacts expire after 14 days. Validating the feed and database together lets the
next run fall back to an older checkpoint if a newer copy is damaged. If all checkpoints
expire, a scheduled or manual collection bootstraps from fresh listings and incomplete
backfills must finish again. Checkpoints contain public comment text and are downloadable by
people with repository artifact access. Only the aggregate feed and eligible snapshots are staged into the public site.

To run a bounded live refresh in an authorized environment with the API key configured:

```sh
uv sync --locked --extra analytics --extra inference --python 3.13
uv run --no-sync python -m regulations_public_comments.analytics.setup_model --directory scratch/model
uv run --no-sync python scripts/refresh_discovery.py \
  --state scratch/discovery-state --feed scratch/discovery.json \
  --model-dir scratch/model --requests 150 --seconds 180
```

Reuse the same state directory on the next run to verify detail and embedding reuse.
Keep generated state and snapshots outside version control.

Activity windows with more than 500 list records are currently withheld if full metadata
enumeration exceeds the request allowance. Discovery also withholds counts when posting
dates are missing. A changed eligible corpus refits topics after seven days or when at
least 10 records and 10% of the prior text inventory changed. Set `EXPLORER_TOPIC_DAYS`
and `EXPLORER_TOPIC_CHANGE` to tune these gates. A deferred fit keeps the last coherent
topic revision in the checkpoint and withholds the new revision from diversity ranking.
The workflow reuses cached passage vectors. The feed carries aggregate topic metrics. Precomputed projections
are published in featured snapshots.

### Validation before rollout

A bounded live refresh observed 22 candidate documents in 51 seconds using 202 requests
and reused an unchanged detail from its checkpoint. It produced a 4.4 KiB feed and a
4.4 MiB SQLite checkpoint, with populated Active and Emerging categories. The first trial
fully collected two small document scopes. In a separate local workload using 180
previously collected records, native analysis encoded 274 passages in 70.73 seconds. A
forced refit after a metadata-only revision reused all 274 passage vectors in 0.77 seconds.
Peak process memory across both analysis runs was approximately 475 MiB. These measurements
document the tested workload. They do not establish a production throughput limit.

After rollout, check that a scheduled Actions run restores the preceding checkpoint and
that newly eligible featured snapshots open at the deployed Pages origin.

## Library

`scripts/build_library.py` builds pre-computed analyses of the documents listed in
[`library/dockets.json`](../library/dockets.json) from the public
[Mirrulations archive](https://registry.opendata.aws/mirrulations/), without an API key. Each
entry has a `document`, `agency`, `title` and optionally `mirrorFolder`, which defaults to the
first segment of the document ID. The workflow does not run this builder yet.

```sh
uv sync --locked --extra analytics --extra inference --python 3.13
uv run --no-sync python -m regulations_public_comments.analytics.setup_model --directory build/explorer-model
uv run --no-sync python scripts/build_library.py build/library/featured.zip \
  --model-dir build/explorer-model
```

Use `--only DOCUMENT_ID` to build chosen documents, `--prior` to reuse a package stored
elsewhere (the output path is the default) and `--cache` to keep downloaded comment files.
Raw comments are written nowhere else.

The builder deduplicates comments by ID, keeps those on the document and applies the withdrawal
filter. Every remaining comment is counted: repeated wording, topics and dates are computed over
a cleaned copy of its text, with HTML remnants, email addresses, phone numbers and the trailing
signature removed. Embeddings cover one representative of each group and every ungrouped comment.

### What is published about comments with contact details

A comment with an apparent email address or phone number is counted but never quoted, listed or
linked. `fullAnalysis.countedOnly` says how many there are. The snapshot records are a random
sample of up to 500 of the other comments, shown with their submitted text.

- A group's `representative` is `{"id", "text", "posted"}` from a member without contact details.
  A group with no such member gets `{"sharedWording": true, "text"}`: the longest run of whole
  sentences of the cleaned text found in at least five members and at least half of them, if it
  has 40 characters or more. Otherwise the group has a count and no `representative`.
- Topic `examples` come only from comments without contact details and can be empty.
- A topic keyword must occur in at least five distinct messages.

### Signature rule

Signatures are only looked for in the last 400 characters. One starts at a closing such as
"Sincerely," or "Thank you.", or at the sentence or line that holds a contact detail or a state
name and ZIP code. What follows may hold at most 40 words and no ordinary prose (common words
such as "the", "not" or "please", or four lowercase words in a row). One exception covers street
names: after "Sincerely" or "Respectfully", a tail with a contact detail that ends in a ZIP code
is removed even if it holds such words. A comment that would be left empty is kept as it is. The
rule misses signatures without a closing, contact detail or ZIP code, and addresses that end in a
non-US postal code.

### Topics

Comments of at most 25 words that only point to an attached file are left out of topic modeling
and counted in `fullAnalysis.attachmentOnly.submissions`. HDBSCAN clusters the other distinct
messages. A cluster holding more than 40% of them is divided with k-means, taking the number of
parts (2 to 8) with the best cosine silhouette, and is left whole if no silhouette reaches 0.1.
Keywords favor terms common inside a topic and rare in the others. Seeds are fixed. A docket
that is one campaign can have one topic.

`dataset.fullAnalysis` holds the exact numbers for all comments, the 20 largest wording groups
and up to 12 topics. Submissions in other or in no topics count as unassigned. Topic,
unassigned and attachment-only submissions add up to `analyzed`. A sampled comment that is the
only one shown from its group has no `groupId`. `fullAnalysis.groups[].shown` lists the sampled
members of each group.

Limitations:

- Only inline comment text is analyzed. Attachments are not read.
- The contact screen looks for email addresses and North American phone number formats. Other
  forms, such as "name at example dot com" or digits without separators, are not detected.
- Comments without contact details are published as submitted, including any name or address
  their writers put in them.
- Much of a docket can fall outside every topic.
- Similar wording does not show who wrote a comment or whether submissions were coordinated.
- The archive can lag behind Regulations.gov, including for withdrawals. With `--verify` and
  `REGULATIONS_GOV_API_KEY`, the builder lists comment headers (about one request for every
  250 comments, within `--requests`), drops comments no longer published, and adds the agency
  summary and docket status. A docket that was published before keeps its earlier entry if
  verification fails.

A docket is rejected if more than 0.1% of its archive files cannot be read. A failed docket
keeps its previous entry. An unchanged listing, builder and docket entry reuse the previous
analysis. A package holds up to 60 analyses and its entries expire 45 days after they were
last confirmed. Stage one with `automatic_featured.stage` and
`build_library.LIBRARY_LIMITS`. The web application currently accepts at most five entries.
