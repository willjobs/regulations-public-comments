# Downloading public comment data from Regulations.gov

## **Preface**

About this code:
* [Historical source documentation](documentation.html) from the original implementation. For current usage, see this README and the [source docstrings](comments_downloader.py).
* [🏃 Quick-start guide](#quick-start-guide)
* [✍️ Blog post](https://medium.com/@wjobs/downloading-public-comments-with-a-simple-to-use-python-wrapper-for-the-regulations-gov-api-7affe8a4dadc) about this code

About the official Regulations.gov API:
* [Official Regulations.gov API documentation](https://open.gsa.gov/api/regulationsgov/)
* [Sign up for an API key](https://open.gsa.gov/api/regulationsgov/#getting-started) to access Regulations.gov data
* [A blog post](https://github.com/willjobs/public-comments-project/blob/main/blogposts/post2/README.md) I wrote about the official API, with examples of the API responses and how to parse it yourself (i.e., without the use of this code)

---
## **Quick Start Guide**

Install `requests` and `python-dateutil` to run the downloader. The notebooks also use `pandas`.

Use the command line to download publicly retrievable comments for a docket or document.

        # download all comments for docket FDA-2021-N-0270 (across all its documents)
        python comments_downloader.py --key DEMO_KEY --docket FDA-2021-N-0270

        # download all comments for document FDA-2009-N-0501-0012
        python comments_downloader.py --key DEMO_KEY --document FDA-2009-N-0501-0012

For more functionality and customization, see [Examples.ipynb](https://github.com/willjobs/regulations-public-comments/blob/master/Examples.ipynb) for example code and output for the following questions:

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

Use `get_request_json` for the raw JSON from individual requests. Detail downloads return a `DownloadSummary` with collected, missing, and duplicate-resource IDs. The docket and document workflows retain available details and report skipped IDs. The CLI exits with status 1 after an incomplete download.

Comment and document detail exports include `attachmentLinks` for pipe-separated URLs and `attachments` for JSON attachment IDs and format metadata. Files are represented by links. Every table and CSV also includes `rawAttributes` as JSON, which preserves additional API fields, absent-versus-null distinctions, and parent relationships inferred during traversal. CSV exports preserve quoted line breaks. Existing CSV headers gain any missing columns while keeping their original order. Detail CSVs append. Header CSVs keep the latest fetched row per ID. SQLite tables gain missing columns and refresh rows by public ID while keeping `sqltime` as the original insertion time.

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

## Tests

Run the recorded-response tests without an API key.

```sh
python -m unittest discover -s tests
```
