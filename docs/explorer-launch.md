# Public Comment Explorer launch

The Explorer is a static Svelte application. The existing GitHub Pages workflow publishes the Explorer at the project root and the documentation under `docs/`. The Explorer header links to a static About page (`web/about/index.html`, published at `about/`), which links to the documentation. Existing guide and API reference URLs continue to work. A single Pages artifact contains the site, the wheel built from the checked-out commit, the pinned Pyodide and MiniLM runtime, and the approved snapshot when configured. The application serves these assets from the Pages origin and uses no backend or custom cross-origin isolation headers.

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
3. Merge the reviewed release change or dispatch **Documentation and Explorer Pages** from `master`. Check the `github-pages` deployment status and open the Explorer at the project root. Follow **About**, then the documentation link, and check that the documentation links back to the Explorer.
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

Check that the deployed example opens and lists original records without an API key, and that a docket from the archive loads without one. Follow an official link, open a repeat group, inspect a topic in the map and list, search an exact phrase, clear the filters and export a subset on desktop and mobile. The live API probe resolves one source and collects one comment with the public demo key when the browser supports WebAssembly JSPI. Verify personal-key entry through the browser's API connection controls with **Remember API key on this device** unchecked. CI exercises 429 recovery with a mocked API response.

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

Two workflows keep the home page current. **Documentation and Explorer Pages** refreshes the
discovery feed daily at 13:24 UTC and deploys the site. **Explorer library** builds the featured
analyses weekly, and the Pages workflow deploys them when it finishes. Both run only on
`master`. The feed needs the repository secret `REGULATIONS_GOV_API_KEY`. The library uses it only
for summaries and comment status.

### Daily discovery feed

To refresh immediately, dispatch **Documentation and Explorer Pages** on `master` with
**Refresh the Regulations.gov discovery feed** enabled. A code-only build restores the latest
available verified feed. The feed does not produce featured analyses. Those come from the
[library](#library).

The job only counts comments. It reads no comment text for the feed, downloads no attachments or
model, and needs no analytics extras.

Recent docket highlights considers up to 40 source documents from recent proposed rules, recent
submissions, and candidates retained for 30 days, taking those counted longest ago first. Recent
activity ranks by records posted in the latest seven completed UTC days. Emerging activity compares
the preceding seven days and requires at least 25 recent records and an increase of 15. Both periods
come from the same 30-day listing, which is read again each day to reflect source corrections.
Counts are withheld when that listing has more than 500 records or a posting date is missing.

A run makes at most 32 requests to find candidates and 1 to 4 for each of the 40 it counts, so 192
before retries. The defaults are 250 requests, including retries, and 300 seconds, of which the last
75 are not used for new requests. Set `EXPLORER_DISCOVERY_REQUESTS` and `EXPLORER_DISCOVERY_SECONDS`
to change them. Expect about 100 requests and about a minute, within a 10-minute job limit.

The feed lists `repeated` and `diverse` as empty categories. Pages built while those rankings existed
require the lists, and hide a category that has no rows.

### Opening a discussion

The guide opens only when requested, from **New to public comments?** or **How it works**.

The home page box accepts a topic, a docket or document ID, or a Regulations.gov URL. IDs and URLs open
directly. Words are matched in the browser against published analyses and the discovery feed as they are
typed. Submitting sends one request to the official `/v4/documents` search for proposed rules, rules and
notices, with 25 results grouped to one per docket. The key travels in the `X-Api-Key` header: the
visitor's own key, or `DEMO_KEY`, whose small shared allowance is easily used up. Results are cached for
the visit, and Back returns to the search without sending it again. A rejected key is reported as such. Typing,
browsing and opening snapshots send no Regulations.gov request.

An opened docket or document loads its comments without a key from the
[Mirrulations](https://registry.opendata.aws/mirrulations/) archive, a public copy of Regulations.gov.
The archive can lag behind, so it may miss new comments or still show ones that have since been changed
or withdrawn. Regulations.gov is the official source. With a personal key, a visitor can check a loaded
collection against it or collect from it directly. When the archive lacks a docket, a visitor without a
key can preview up to four comments from Regulations.gov. The preview can stop earlier if it reaches its
request limit. See [Loading from the archive](../web/README.md#loading-from-the-archive).

Featured analyses and highlight rows with a published snapshot open on Overview from precomputed
analytics, without an API key or browser collection. Other highlight rows open the document lookup inside
Explorer. **Get latest comments for this document**, under **About this dataset**, loads the archive's records
without a key, or collects current records from Regulations.gov with a personal key. The home page shows the synthetic example when real discovery and featured entries
are unavailable. Existing links still work.

### Link preview images

Shared links show a 1200x630 image. The site's own is committed as `web/public/social.png`. Staging
draws one for each published analysis at `analyses/<id>/social.png` with its title, headline finding,
agency and comment count. Drawing needs Pillow, which the Pages workflow adds to the staging step only,
and the fonts that `npm ci` installs under `web/node_modules`. Without them, or if one image cannot be
drawn, that page uses the site image and staging continues. To stage the images locally, run the staging
command through `uv run --locked --with pillow==13.0.0`. The docstring of `scripts/social_images.py`
gives the command that redraws the site image.

The Share dialog gives `analyses/<id>/` for an unchanged Overview of a featured snapshot. That static
page carries the analysis title and description for link previews and forwards to the app. Links to any
other view keep their full query string.

### Recovery of the feed

The workflow uploads `explorer-discovery-v1` before Pages deployment. It restores from completed
`master` runs of this workflow, including runs where the later Pages deployment failed. Artifacts
expire after 14 days. Validating the feed and database together lets the next run fall back to an
older checkpoint if a newer copy is damaged. If all checkpoints expire, a scheduled or manual
collection bootstraps from fresh listings, and a code-only build carries the published
`discovery.json` forward.

The checkpoint records which documents are candidates and when each was last counted. An earlier
checkpoint that also holds comment text is accepted, and the next refresh removes that text before
uploading. Only the aggregate feed is staged into the public site.

To run a bounded live refresh in an authorized environment with the API key configured:

```sh
uv sync --locked --python 3.13
uv run --no-sync python scripts/refresh_discovery.py \
  --state scratch/discovery-state --feed scratch/discovery.json --requests 100 --seconds 180
```

Keep generated state and snapshots outside version control.

## Library

`scripts/build_library.py` builds pre-computed analyses of the documents listed in
[`library/dockets.json`](../library/dockets.json) from the public
[Mirrulations archive](https://registry.opendata.aws/mirrulations/), without an API key. Each
entry has a `document`, `agency`, `title` and optionally `mirrorFolder`, which defaults to the
first segment of the document ID.

### How the library is chosen

The file is edited by hand. It lists proposed rules and notices worth reading in full, and the
library publishes one analysis for each. To add a docket:

1. Add an entry with the document ID (not the docket ID), agency, a short title and, when the
   archive uses another agency folder, `mirrorFolder`.
2. Build it locally with `--only DOCUMENT_ID` and review the result.
3. Merge to `master`. A change to the list starts **Explorer library**, and the site deploys when
   it finishes.

Removing an entry takes its analysis and link page off the site at the next deployment. The file
holds up to 60 entries.

### Weekly build

**Explorer library** runs on Saturdays at 02:17 UTC, on demand, and when `library/dockets.json` or
the library scripts change on `master`. It restores the published package and runs
`scripts/refresh_library.py`. The workflow installs `poppler-utils`, `antiword` and `unrtf`, which
read attachments.

- A new or changed docket is built from the archive. An unchanged one is reused, which renews
  its age without changing its collection date.
- Dockets are built in parallel, each in its own process with one model thread and one numeric
  thread. There is one process for each CPU, or fewer when there is less than 3 GB of free memory
  for each. Only the parent writes the package, and it saves after every docket. A failed or
  killed process fails only its docket. The processes are started without credentials.
- New dockets go first, then those confirmed longest ago, and the largest first among those
  confirmed on the same day.
- No docket is started unless its estimated time fits within `--minutes` (300 in the workflow),
  except early in the run. At that limit, dockets still building are stopped. The run summary
  lists what was deferred. A deferred docket keeps any earlier analysis, and the next run takes
  it up: wait for Saturday, or dispatch **Explorer library** again with **Ignore the stored
  library** off. The workflow does not dispatch itself.
- Comments that the archive marks withdrawn are dropped. The workflow does not check comments
  against Regulations.gov.
- With the API key, a few requests add the agency summary and comment status to each docket. A
  failed lookup keeps the earlier values and never fails a docket. No key is needed to build.
- A docket that fails keeps its earlier entry. The run summary lists failed dockets. The refresh
  step is stopped after 320 minutes and the job after 350. What was saved is kept.

A stored analysis is reused while the docket's entry and archive listings (comments, attachments
and the archive's extracted text) are unchanged, along with the library analysis, extraction,
topic, duplicate, standout word and embedding model versions. Code and dependency
changes alone rebuild nothing. Bump `LIBRARY_ANALYSIS_VERSION` in `scripts/build_library.py`
with any change to what the analysis or the screening of comments puts out, including one that a
dependency upgrade brings. Bump `WORDS_VERSION` in
`src/regulations_public_comments/analytics/_words.py` with any change to how words are chosen or
to the typical shares, which `scripts/build_word_baseline.py` writes. To rebuild without a version change, dispatch the workflow with
**Ignore the stored library**.

A first build of the 15 listed dockets, about 300,000 comments with 10,000 attachments, is estimated at
one and a half to two hours on a four-CPU runner. Embedding the attachment text takes most of the added
time, and downloading takes little. A run that reuses every docket takes minutes.

An entry expires 45 days after it was last confirmed against the archive, so a docket that keeps
failing eventually leaves the site.

### Storage and deployment

The workflow stores the package as the `explorer-library-v1` artifact for 90 days, including
after a failed or timed-out run. Every deployment restores the newest valid artifact from a
completed `master` run and falls back to earlier ones when a copy is damaged or expired. It then
publishes the package at `library/featured.zip`, which is used when no artifact is usable. A
deployment fails, leaving the site as it is, when the published copy cannot be read or is invalid.
A site with no library builds normally.

The first library was built outside GitHub Actions and reviewed. It is attached to the
`library-seed` pre-release, so the first deployment can publish it and the first library run reuses
it. It is used only when there is no artifact or published copy, and only when its digest matches
`SEED_SHA256` in `scripts/library_assets.py`. If it is missing, changed or more than 45 days old, the
first library run builds every docket.

The cards under **All analyses** show each docket's official comment deadline, which staging copies from
the snapshot into `featured.json`. A docket without a known deadline shows no date.

A listed document without a library entry keeps the analysis the site already publishes, for up
to 45 days after its snapshot date. Before there is any library, every published analysis is kept.
This holds existing `analyses/<id>/` links while the first build runs. The
`EXPLORER_FEATURED_SNAPSHOTS` variable is used only when neither source has an analysis.

### Rolling back

To return to an earlier library, delete the newer `explorer-library-v1` artifacts from their
workflow runs, then dispatch **Documentation and Explorer Pages**. Deployments and the next build
use the newest artifact that remains. To remove one analysis, remove its docket from the list. If
the stored copies are all unusable and block deployments or builds, dispatch **Explorer library**
with **Ignore the stored library** enabled. That build starts from nothing.

### Building locally

```sh
uv sync --locked --extra analytics --extra inference --python 3.13
uv run --no-sync python -m regulations_public_comments.analytics.setup_model --directory build/explorer-model
uv run --no-sync python scripts/build_library.py build/library/featured.zip \
  --model-dir build/explorer-model
```

Install `poppler-utils`, `antiword` and `unrtf` first. The builder stops if one is missing.
Use `--only DOCUMENT_ID` to build chosen documents, `--prior` to reuse a package stored
elsewhere (the output path is the default) and `--cache` to keep downloaded comment files and
extracted attachment text. The cached text is not masked, so keep that directory private and
outside version control. Raw comments are written nowhere else.

The builder deduplicates comments by ID, keeps those on the document and applies the withdrawal
filter. Every remaining comment is counted: repeated wording, topics and dates are computed over
a cleaned copy of its submitted text and then of its attachments, with HTML remnants, email
addresses, phone numbers and the trailing signature removed. Embeddings cover one representative
of each group and every ungrouped comment.

### Attachments

For each attachment that a comment's record lists without a restriction, the builder takes the
first usable text of:

1. the text that the archive already extracted from a PDF
   (`derived-data/.../extracted_txt/comments_extracted_text/`)
2. the file itself, in the order DOCX, plain text, RTF, PDF and DOC
   (`raw-data/.../comments_attachments/`), including numbered duplicate copies

Archive text that has lost its line breaks is used only when the file itself gives nothing better,
since signatures and letterheads are found by their lines.

Images, spreadsheets, slides and scans have no text here, since nothing runs OCR. Text is
rejected when it is only a few words or looks garbled, has page numbers and repeated headers
removed, and is cut at 40,000 characters. Up to 20 attachments of a comment are read. What an
attachment repeats from the submitted text is not added again. A comment that only says "see
attached" is then analyzed as its attachment, and `fullAnalysis.attachmentOnly` counts only those
with no readable text. `fullAnalysis.attachmentText` gives the comments and files whose text was
used and the attachments that could not be read.

Grouping compares all of the text. Topic keywords use the first 20,000 characters of a comment,
and embeddings the submitted text plus the first 8,000 characters of its attachments.

Files are treated as hostile input. They come only from the archive's host over HTTPS without
redirects, are limited to 25 MiB, are written to a temporary directory and deleted after use, and
are read by a separate process with a 30-second limit, a 160 kB output limit and, on Linux, limits
on memory, processor time and file size. A file that cannot be read is counted and skipped. A
docket is rejected when more than 1% of its attachments (and more than three) cannot be downloaded.

### What is published about comments with contact details

A comment whose submitted text has an apparent email address, phone number or postal address is
counted but never quoted, listed or linked, along with its attachments.
`fullAnalysis.countedOnly` says how many there are. The snapshot records are a random sample of up
to 500 of the other comments, shown with their submitted text apart from recognized signatures,
followed by their attachment text.

Contact details in attachment text do not hide a comment. They are replaced with `[email]`,
`[phone number]`, `[address]` (street, post office box, and city, state and ZIP code) or
`[ID number]`, a letterhead's contact block with `[contact block removed]`, and recognized
signatures with `[signature removed]`. Addresses of rulemaking agencies stay. Attachment text that
still matches the contact screen is analyzed but not shown. Up to 6,000 characters of it are shown
for each comment, or 3,000 or 1,500 when a snapshot would exceed 5 MB, followed by a note that it
continues in the official record.

- A group's `representative` is `{"id", "text", "posted"}` from a member without contact details.
  A group with no such member gets `{"sharedWording": true, "text"}`: the longest run of whole
  sentences of the cleaned text found in at least five members and at least half of them, if it
  has 40 characters or more. Otherwise the group has a count and no `representative`.
- Topic `examples` come only from comments without contact details and can be empty.
- A topic keyword must occur in at least five distinct messages, and so must a topic's `name`.

A topic's optional `name` is one or two phrases that set its comments apart from the others. Where
many of its comments share a sentence, as in a form letter, that sentence is the name, in quotation
marks. `analytics/_topic_names.py` chooses both by counting words, for the library and for
collections analyzed in the browser. A topic of fewer than ten distinct messages, or one that
nothing sets apart, has no `name` and is shown by its keywords. The docket's title and a general stop list are its only other
inputs.

### Signatures

Published text (records, group representatives, shared wording and topic examples) has a
recognized trailing signature replaced with `[signature removed]`. A closing such as
"Sincerely," stays. The official record linked from each comment has the full text. The rule in
`hide_signature` looks at the last 400 characters for a name, title, organization or place after
a closing, a place that ends the comment after a name, or a short name on its own last line. It
leaves a signature when unsure, so names remain in some comments. The web app leaves the mark out
of excerpts, search and wording comparisons.

The analysis removes signatures with a separate rule. Signatures are only looked for in the last 400 characters. One starts at a closing such as
"Sincerely," or "Thank you.", or at the sentence or line that holds a contact detail or a state
name and ZIP code. What follows may hold at most 40 words and no ordinary prose (common words
such as "the", "not" or "please", or four lowercase words in a row). One exception covers street
names: after "Sincerely" or "Respectfully", a tail with a contact detail that ends in a ZIP code
is removed even if it holds such words. A comment that would be left empty is kept as it is. The
rule misses signatures without a closing, contact detail or ZIP code, and addresses that end in a
non-US postal code.

### Topics

Comments of at most 25 words that only point to an attached file with no readable text are left out of topic modeling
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

- Scanned pages and images are not read. Tables, footnotes, headers and text boxes in attachments
  can be lost or out of order.
- Names, places and other personal details in the body of an attachment stay, and the masking
  rules miss some forms of addresses and signatures.
- The contact screen looks for email addresses and North American phone number formats. Other
  forms, such as "name at example dot com" or digits without separators, are not detected.
- Comments without contact details are published as submitted apart from recognized signatures,
  including names or places their writers put elsewhere in them.
- Much of a docket can fall outside every topic.
- Similar wording does not show who wrote a comment or whether submissions were coordinated.
- The archive can lag behind Regulations.gov. Comments it marks withdrawn are dropped, and the
  workflow does not check for later withdrawals.

A docket is rejected if more than 0.1% of its comment files cannot be read. A failed docket
keeps its previous entry. A package holds up to 60 analyses and its entries expire 45 days after they were
last confirmed. `scripts/library_assets.py stage PACKAGE web/public` stages one the way the workflow
does.
