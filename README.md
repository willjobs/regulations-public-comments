# Downloading public comment data from Regulations.gov

## **Preface**

About this code:
* [API reference](documentation.html) generated from the current Python docstrings.
* [Quick-start guide](#quick-start-guide)
* [Blog post](https://medium.com/@wjobs/downloading-public-comments-with-a-simple-to-use-python-wrapper-for-the-regulations-gov-api-7affe8a4dadc) about this code

About the official Regulations.gov API:
* [Official Regulations.gov API documentation](https://open.gsa.gov/api/regulationsgov/)
* [Sign up for an API key](https://open.gsa.gov/api/regulationsgov/#getting-started) to access Regulations.gov data
* [A blog post](https://github.com/willjobs/public-comments-project/blob/main/blogposts/post2/README.md) I wrote about the official API, with examples of the API responses and how to parse it yourself (i.e., without the use of this code)

---
## **Quick Start Guide**

### Install with pip

Use Python 3.11 through 3.15. From a clone, create a virtual environment and install the package with pip.

```sh
git clone https://github.com/willjobs/regulations-public-comments.git
cd regulations-public-comments
python -m venv .venv
source .venv/bin/activate
python -m pip install .
```

On Windows PowerShell, use `.\.venv\Scripts\Activate.ps1` in place of the `source` command.

Use `python -m pip install -e .` if you want Python to pick up local source changes. For a direct install from GitHub, with Git installed, run:

```sh
python -m pip install git+https://github.com/willjobs/regulations-public-comments.git
```

### Install with uv

Install uv, then clone the repo and set up the project's virtual environment. [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/)

```sh
git clone https://github.com/willjobs/regulations-public-comments.git
cd regulations-public-comments
uv sync
uv run regulations-public-comments --help
```

To install the CLI directly from GitHub so you can run it outside the checkout, use:

```sh
uv tool install git+https://github.com/willjobs/regulations-public-comments.git
regulations-public-comments --help
```

If your shell cannot find the command, run `uv tool update-shell` and open a new terminal.

### Download comments

[Get a Regulations.gov API key](https://open.gsa.gov/api/regulationsgov/#getting-started) for bulk downloads. `DEMO_KEY` works for small experiments.

```sh
regulations-public-comments --key DEMO_KEY --docket FDA-2021-N-0270
regulations-public-comments --key DEMO_KEY --document FDA-2009-N-0501-0012
python -m regulations_public_comments --help
```

The CLI writes a CSV named after the docket or document in the current directory. You can set `REGULATIONS_GOV_API_KEY` and omit `--key` to keep your key out of the command line. An explicit `--key` takes precedence.

Copy [`.env.example`](.env.example) to `.env` to try the public `DEMO_KEY`. Replace it with your own key for bulk downloads. Git ignores `.env`. The CLI reads its process environment, so use `--env-file` to load the file with uv.

```sh
uv run --env-file .env regulations-public-comments --docket FDA-2021-N-0270
```

Use the Python API if you want to choose the output path, write to SQLite, or inspect the download summary.

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    summary = downloader.gather_comments_by_document(
        "FDA-2009-N-0501-0012",
        csv_filename="comments.csv",
    )
    print(len(summary.collected_ids), summary.complete)
```

After installing the package, existing source checkouts can still use `from comments_downloader import CommentsDownloader` or run `python comments_downloader.py` from the checkout. Use the package import and installed command in new code.

For more functionality and customization, see [the examples notebook](examples/Examples.ipynb) for example code for the following questions:

* How do I download all comments associated with a docket?
* How do I download all comments associated with *multiple* dockets?
* How do I download all comments associated with a document?
* How do I download all comments associated with *multiple* documents?
* How do I find out the number of [dockets/documents/comments] that would be returned by a query using some parameters?
* How do I download all [dockets/documents/comments] associated with some parameters?

---
## **What is this?**

This code came about as the result of a final project for a course I took at UMass Amherst ("Text as Data"). The results are in [this repo](https://github.com/willjobs/public-comments-project), which has [the final poster](https://github.com/willjobs/public-comments-project/blob/main/poster.pdf), and [milestone blog posts](https://github.com/willjobs/public-comments-project/tree/main/blogposts) folder.

The goal of this code is to provide an easier mechanism to query for and download data from Regulations.gov using their public API. This code submits requests to the API and parses the responses, downloading the data into either a sqlite database or a CSV.

A docket export lists its documents with `filter[docketId]`, then queries comments with each document's internal `objectId` in `filter[commentOnId]`. The export covers the public comment resources the API makes available through those documents. Agencies can limit publication or group submissions, so the resource count can differ from the number of submissions. [GSA data limitations](https://open.gsa.gov/api/regulationsgov/#data-limitations)

The downloader follows returned pagination metadata and requests up to 250 rows per page by default. GSA's guide describes 20 pages per query, and a December 2026 live test of the comments endpoint allowed 40. The downloader treats either as a query window and resumes from the last modification timestamp with inclusive overlap, a stable secondary sort, and ID deduplication. `max_items` limits unique results. When a window is saturated and a continuation cannot advance safely, retrieval raises an incomplete-download error and keeps the pages already written.

Response timestamps are ISO 8601 and include an offset. Send `lastModifiedDate` filters in Eastern time as `YYYY-MM-DD HH:MM:SS`. The downloader converts response instants using `America/New_York` before resuming. If a continuation would fall in the repeated hour when daylight saving ends, it reports an incomplete download. A narrower query can sometimes avoid a saturated or ambiguous boundary. Use `YYYY-MM-DD` for `postedDate` filters. [GSA bulk example](https://open.gsa.gov/api/regulationsgov/#searching-for-comments-1)

API limits vary. The [gateway manual](https://api.data.gov/docs/developer-manual/) lists general defaults, and the live response headers report the current quota. The downloader retries transient errors and honors `Retry-After` when rate-limit waiting is enabled and the delay fits the per-request budget. It defaults to one hour. Set `CommentsDownloader(api_key, rate_limit_wait_seconds=...)` to adjust this or use zero to disable rate-limit waits. Without a valid header the retry interval is 20 minutes. A longer wait produces an HTTP error with its original response, and detail records collected so far are written before it is raised. Use your own key for bulk downloads.

Note that there are essentially two high-level APIs, what I call the "header" and "details" APIs. The "header" API is https://api.regulations.gov/v4/{data_type} (with {data_type} replaced by either "comments", "documents", or "dockets"). This API returns some general information about items (comments, etc.) matching search criteria specified using parameters. The "details" API is https://api.regulations.gov/v4/{data_type}/{itemId}, which returns detailed information about one *specific item*. For example, to see the plain-text of a comment, this details API needs to be used.

Use `get_request_json` for the raw JSON from individual requests to the Regulations.gov HTTPS origin. The downloader reports redirects as HTTP errors with the original response attached. Detail downloads return a `DownloadSummary` with collected, missing, and duplicate-resource IDs. The docket and document workflows retain available details and report skipped IDs. The CLI exits with status 1 after an incomplete download.

Comment and document detail exports include `attachmentLinks` for pipe-separated URLs and `attachments` for JSON attachment IDs and format metadata. Files are represented by links. Every table and CSV also includes `rawAttributes` as JSON, which preserves additional API fields, absent-versus-null distinctions, and parent relationships inferred during traversal. CSV exports preserve quoted line breaks. Existing CSV headers gain any missing columns while keeping their original order. Detail CSVs append. Header CSVs keep the latest fetched row per ID and preserve populated user-added fields when a row is refreshed. SQLite tables gain missing columns and refresh rows by public ID while keeping `sqltime` as the original insertion time.

Use one writer per CSV destination. If a detail download is interrupted during retrieval, the downloader writes buffered records before propagating the interruption. When using SQLite and CSV together, each batch commits to SQLite first. A CSV write failure reports that SQLite commit so callers can reconcile the outputs.

Python applications can configure the `regulations_public_comments` logger to receive progress and quota messages at INFO, incomplete detail warnings at WARNING, and retry diagnostics at DEBUG. Set `verbose=False` on `gather_headers` to suppress its progress messages. The CLI prints progress and warnings to standard output.

`IncompleteDownloadError` and its subclasses distinguish pagination failures and invalid API responses. A detail failure can carry a `partial_summary` with the IDs saved and skipped so far. Requests HTTP errors keep their original type and response.

Note that there are some idiosyncracies in the data itself. For example, there are comments not associated with any documents, documents not associated with a docket, many documents without comments, etc. By far, the document types with the most comments are "Proposed Rule" and "Rule" types. To query for these, one could use this filter: `filter[documentType]: 'Proposed Rule,Rule'`. 


---

## **Database Schema**

There are six tables, two each for dockets, documents, and comments. One of each pair is the "header" table and the the other is the "detail" table. The "header" table is what is returned by the Regulations.gov [dockets/documents/comments] endpoint, and is a query for possibly multiple of these items. It contains a small number of metadata fields. The "detail" table is what is returned by the Regulations.gov endpoint for a specific item (e.g., `dockets/EXAMPLE-DOCKET-ID`). It contains more fields with data like the plain-text of a comment.

The six tables are: `dockets_header`, `dockets_detail`, `documents_header`, `documents_detail`, `comments_header`, and `comments_detail`. For definitions of these fields, see the [Regulations.gov API documentation](https://open.gsa.gov/api/regulationsgov/#api-calls). `sqltime` is a field I added indicating when a given row was inserted into the table.

### **dockets_header**

        docketId            TEXT    NOT NULL UNIQUE,
        agencyId            TEXT,
        docketType          TEXT,
        title               TEXT,
        lastModifiedDate    TEXT,
        objectId            TEXT,
        rawAttributes       TEXT,
        sqltime             TIMESTAMP DEFAULT CURRENT_TIMESTAMP

### **dockets_detail**

        docketId        TEXT    NOT NULL UNIQUE,
        agencyId        TEXT,
        category        TEXT,
        dkAbstract      TEXT,
        docketType      TEXT,
        effectiveDate   TEXT,
        field1          TEXT,
        field2          TEXT,
        generic         TEXT,
        keywords        TEXT,
        legacyId        TEXT,
        modifyDate      TEXT,
        objectId        TEXT,
        organization    TEXT,
        petitionNbr     TEXT,
        program         TEXT,
        rin             TEXT,
        shortTitle      TEXT,
        subType         TEXT,
        subType2        TEXT,
        title           TEXT,
        rawAttributes       TEXT,
        sqltime         TIMESTAMP DEFAULT CURRENT_TIMESTAMP

### **documents_header**

        documentId          TEXT    NOT NULL UNIQUE,
        agencyId            TEXT,
        allowLateComments   INTEGER,
        openForComment      INTEGER,
        withinCommentPeriod INTEGER,
        commentEndDate      TEXT,
        commentStartDate    TEXT,
        docketId            TEXT,
        documentType        TEXT,
        frDocNum            TEXT,
        lastModifiedDate    TEXT,
        objectId            TEXT,
        postedDate          TEXT,
        subtype             TEXT,
        title               TEXT,
        withdrawn           INTEGER,
        rawAttributes       TEXT,
        sqltime             TIMESTAMP DEFAULT CURRENT_TIMESTAMP

### **documents_detail**

        documentId              TEXT    NOT NULL UNIQUE,
        additionalRins          TEXT,
        agencyId                TEXT,
        allowLateComments       INTEGER,
        authorDate              TEXT,
        authors                 TEXT,
        category                TEXT,
        cfrPart                 TEXT,
        city                    TEXT,
        comment                 TEXT,
        commentEndDate          TEXT,
        commentStartDate        TEXT,
        country                 TEXT,
        docAbstract             TEXT,
        docketId                TEXT,
        documentType            TEXT,
        effectiveDate           TEXT,
        exhibitLocation         TEXT,
        exhibitType             TEXT,
        field1                  TEXT,
        field2                  TEXT,
        firstName               TEXT,
        frDocNum                TEXT,
        frVolNum                TEXT,
        govAgency               TEXT,
        govAgencyType           TEXT,
        implementationDate      TEXT,
        lastName                TEXT,
        legacyId                TEXT,
        media                   TEXT,
        modifyDate              TEXT,
        objectId                TEXT,
        ombApproval             TEXT,
        openForComment          INTEGER,
        organization            TEXT,
        originalDocumentId      TEXT,
        pageCount               TEXT,
        paperLength             INTEGER,
        paperWidth              INTEGER,
        postedDate              TEXT,
        postmarkDate            TEXT,
        reasonWithdrawn         TEXT,
        receiveDate             TEXT,
        regWriterInstruction    TEXT,
        restrictReason          TEXT,
        restrictReasonType      TEXT,
        sourceCitation          TEXT,
        startEndPage            TEXT,
        stateProvinceRegion     TEXT,
        subject                 TEXT,
        submitterRep            TEXT,
        submitterRepCityState   TEXT,
        subtype                 TEXT,
        title                   TEXT,
        topics                  TEXT,
        trackingNbr             TEXT,
        withdrawn               INTEGER,
        zip                     TEXT,
        attachmentLinks         TEXT,
        attachments             TEXT,
        rawAttributes       TEXT,
        sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP

### **comments_header**

        commentId               TEXT    NOT NULL UNIQUE,
        agencyId                TEXT,
        docketId                TEXT,
        commentOn               TEXT,
        commentOnDocumentId     TEXT,
        documentType            TEXT,
        lastModifiedDate        TEXT,
        objectId                TEXT,
        postedDate              TEXT,
        title                   TEXT,
        withdrawn               INTEGER,
        rawAttributes       TEXT,
        sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL

### **comments_detail**

        commentId               TEXT    NOT NULL UNIQUE,
        agencyId                TEXT,
        category                TEXT,
        city                    TEXT,
        comment                 TEXT,
        commentOn               TEXT,
        commentOnDocumentId     TEXT,
        country                 TEXT,
        docAbstract             TEXT,
        docketId                TEXT,
        documentType            TEXT,
        duplicateComments       INTEGER,
        field1                  TEXT,
        field2                  TEXT,
        firstName               TEXT,
        govAgency               TEXT,
        govAgencyType           TEXT,
        lastName                TEXT,
        legacyId                TEXT,
        modifyDate              TEXT,
        objectId                TEXT,
        openForComment          INTEGER,
        organization            TEXT,
        originalDocumentId      TEXT,
        pageCount               TEXT,
        postedDate              TEXT,
        postmarkDate            TEXT,
        reasonWithdrawn         TEXT,
        receiveDate             TEXT,
        restrictReason          TEXT,
        restrictReasonType      TEXT,
        stateProvinceRegion     TEXT,
        submitterRep            TEXT,
        submitterRepCityState   TEXT,
        subtype                 TEXT,
        title                   TEXT,
        trackingNbr             TEXT,
        withdrawn               INTEGER,
        zip                     TEXT,
        attachmentLinks         TEXT,
        attachments             TEXT,
        rawAttributes       TEXT,
        sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP

## Development

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from a clone.

```sh
uv sync --locked
uv run ruff check .
uv run ruff format .
uv run mypy
uv run --offline --no-sync pytest
uv run --offline --no-sync pytest --cov=regulations_public_comments
```

The test suite replays sanitized API recordings and uses mock responses. It runs without an API key and blocks network connections. To build a wheel and source distribution locally, run `uv build --no-sources`.

Regenerate the API reference with `uv run python scripts/generate_api_docs.py`. To run the optional live smoke test, set `REGULATIONS_GOV_API_KEY` and run `REGULATIONS_RUN_LIVE_TESTS=1 uv run pytest -m live`. This sends one request to Regulations.gov. CI uses the recorded fixtures.

The [notebooks](examples/) are optional. To run them, install Jupyter and pandas in an environment that also has the package installed. The historical [API experiments](examples/Tests.ipynb) make real API requests and can use substantial quota.

### API cassettes

The fixtures in `tests/cassettes/` contain sanitized responses recorded from Regulations.gov v4. Replay uses VCR.py with `record_mode="none"` and checks that the downloader makes every recorded request in order. The suite uses synthetic HTTP responses for errors and pagination boundary cases.

| Scenario | HTTP requests | Replay checks |
| --- | ---: | --- |
| `docket` | 2 | Docket detail and a filtered listing return the same resource ID |
| `documents` | 2 | Three documents are listed and the first detail exports to CSV and SQLite |
| `document-comments` | 8 | Four comments retain their parent relationship, optional fields and attachment metadata through export |
| `docket-comments` | 19 | Eight unique comments across two parent documents export with the correct relationships |
| `document-fallback` | 11 | The test omits `objectId` from one document header in memory and verifies the detail lookup, parent relationship and four comment exports |
| `pagination` | 3 | Two pages at size five export eight unique documents in order |
| `comment-pagination` | 4 | A parent lookup, count probe and two pages export seven unique comment headers to CSV and SQLite in order |
| `empty` | 2 | An empty document listing terminates without detail calls or exported rows |

### Refresh a cassette

Refresh fixtures when API behavior or test coverage changes. The recorder requires an explicit scenario, a public source ID, and `REGULATIONS_GOV_API_KEY` in the environment. Use a document ID for `document-comments` and `comment-pagination`. The other scenarios take a docket ID. See the [Regulations.gov v4 API documentation](https://open.gsa.gov/api/regulationsgov/).

```sh
uv run python scripts/record_cassettes.py --list
uv run python scripts/record_cassettes.py --scenario documents --input-id PUBLIC-DOCKET-ID
```

Choose a small source result set. The recorder probes counts before fetching comment details, defaults to 20 HTTP requests and eight items, and stops on rate limits. `--request-budget` and `--item-budget` allow explicit overrides. The `pagination` and `comment-pagination` scenarios need at least six documents or comments, respectively, to cross the API's five-item minimum page size. The `docket-comments` scenario needs comments on at least two parents.

For `document-fallback`, choose a small docket whose last listed document under the downloader's sort has comments. The harness removes that header's `objectId` after VCR captures or replays the HTTP response. The cassette records the real listing, detail lookup and comment responses. The omission is a controlled test condition.

The command writes to a fresh directory outside the repository, checks the serialized cassette for policy violations, and runs replay in a separate process with network access blocked and the API key removed. CI disables live collection. Use `--staging-parent` to select a writable directory outside the repository if needed.

Review both staged JSON files. Check the request sequence, counts, synthetic IDs, export expectations, and any changes to the fields retained from the API. Copy the reviewed cassette and its matching scenario JSON file into `tests/cassettes/`, inspect the Git diff, and rerun the offline suite. Validation requires exactly one cassette and one metadata file per registered scenario. A targeted validation run is also available.

```sh
uv run --offline --no-sync python -m pytest tests/test_cassette_validation.py
```

Recording keeps allowlisted API structure and replaces identifiers, submitter fields, free text, and attachment URLs with synthetic values. The recorder strips request headers and credentials, discards unknown fields, and rejects unsupported payloads. Real dates and aggregate counts retained for replay may still be linkable to public records. The validator checks the stored schema and scans for contact and credential patterns, but it cannot establish that a fixture is fully anonymous.
