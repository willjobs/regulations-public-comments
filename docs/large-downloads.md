# Large and interrupted downloads

## How do I process rows as they come in?

Use the iterator methods if you want to work with rows in Python. This prints the first three matching document IDs without creating an export file.

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    for row in downloader.iter_headers(
        "documents", {"filter[docketId]": "FDA-2021-N-0270"}, max_items=3
    ):
        print(row["documentId"], row.get("title"))
```

Use `iter_details` when you already have IDs, or `iter_comments_by_document` and `iter_comments_by_docket` to get comment details directly. The comment iterators skip missing and duplicate resources by default. Set `skip_missing=False` or `skip_duplicates=False` to surface the corresponding failures.

## How do I pick up a SQLite download that stopped?

Run the same download again with the same database and add `resume=True`. Here I'm using a docket, but this also works with `gather_comments_by_document` and `gather_details`.

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    summary = downloader.gather_comments_by_docket(
        "FDA-2021-N-0270", db_filename="comments.db", resume=True
    )

print("Newly collected:", len(summary.collected_ids))
print("Reused from SQLite:", len(summary.resumed_ids))
print("Missing:", summary.missing_ids)
print("Duplicate resources:", summary.duplicate_ids)
print("Complete:", summary.complete)
```

Resume requires a file-backed SQLite database as the only destination. The downloader rediscovers IDs and reuses matching saved detail rows. Previously missing records are tried again. To refresh existing details from the API, omit `resume=True`.

## What was saved if the download stopped?

A detail export tries to write buffered rows if retrieval stops. A raised error may carry a progress report. Around your download call, you can use:

```python
from regulations_public_comments import get_download_failure

try:
    summary = downloader.gather_details("comments", comment_ids, db_filename="comments.db")
except (Exception, KeyboardInterrupt) as error:
    failure = get_download_failure(error)
    if failure is not None:
        print("Saved before failure:", failure.summary.collected_ids)
        print("Failed ID:", failure.failed_id)
        if failure.sqlite_only_ids:
            print("Saved only to SQLite:", failure.sqlite_only_ids)
    raise
```

Run the call inside the downloader's `with` block. `IncompleteDownloadError` covers failures such as a pagination cursor that cannot advance and invalid API responses. HTTP errors raised by Requests keep their original response. The CLI exits with status 1 for an incomplete download.

## Can I use the Mirrulations archive for a large docket?

`MirrulationsDownloader`, or `--source mirrulations` on the command line, reads the public [Mirrulations](https://registry.opendata.aws/mirrulations/) copy of Regulations.gov without an API key or quota. The API is the official source. The archive can lag behind it, and a later withdrawal or edit may not be reflected. It reads 32 comments at a time and writes them in batches of 500, so the whole docket is never held in memory. Change this with `MirrulationsDownloader(threads=...)`.

`resume=True` works as it does for the API, with a file-backed SQLite database as the only destination. Saved rows are reused without checking the archive for a later change. To refresh them, omit `resume=True`. Rows for comments that have since been withdrawn stay in the database, so use a new file to drop them.

The download stops with `IncompleteDownloadError` if the archive cannot be listed, or if more than 10 comments and more than 5% of the docket's comments cannot be read. Otherwise unreadable comments are listed in `missing_ids`, and the CLI exits with status 1. Comments that the archive marks as unavailable are listed there too, without counting toward that limit.

## What happens at the API limits?

The downloader follows the page metadata returned by the API. When a query reaches the end of its page window, the downloader continues from the last modification time, overlaps the boundary, and counts each ID once. If it cannot move past a saturated timestamp or an ambiguous time during the daylight saving change, it raises an incomplete-download error. A narrower query can help. Use `YYYY-MM-DD` for `postedDate` and Eastern time in `YYYY-MM-DD HH:MM:SS` format for `lastModifiedDate` filters. [Regulations.gov bulk query example](https://open.gsa.gov/api/regulationsgov/#searching-for-comments-1)

Use your own key for bulk downloads. The API response headers report the current quota. When rate-limit waiting is enabled, the downloader honors `Retry-After` if the delay fits its per-request budget. The default budget is one hour, and the fallback delay without a valid header is 20 minutes. Change the budget with `CommentsDownloader(api_key, rate_limit_wait_seconds=...)`, or set it to zero to disable rate-limit waits. The `regulations_public_comments` logger reports progress and quota at INFO, incomplete detail downloads at WARNING, and retries at DEBUG.
