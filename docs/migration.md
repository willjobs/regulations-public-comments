# Migrating from 1.x to 2.0

Version 2.0 packages the downloader as an installable Python library and command-line tool. It also updates Regulations.gov pagination, download recovery, and export handling.

## Installation and imports

Use Python 3.11 through 3.14 and install the current release from PyPI with `python -m pip install regulations-public-comments`. The downloader no longer requires pandas at runtime. Pandas and Jupyter remain useful for working with the example notebooks. [Installation guide](installation.md)

Update imports in your Python scripts to use the installed package.

```python
from regulations_public_comments import CommentsDownloader
```

The old `comments_downloader` import and script continue to work from an installed source checkout. The installed command is `regulations-public-comments`. Supply either `--document` or `--docket`, and use `--key` or set `REGULATIONS_GOV_API_KEY`.

## Download results and error handling

The public download methods retain their familiar names and destination arguments. `gather_details`, `gather_comments_by_document`, and `gather_comments_by_docket` now return a `DownloadSummary` with collected, missing, duplicate, and resumed IDs. Check `summary.complete` before treating an export as complete. `gather_headers` still returns `None` and now respects `max_items` as a limit on unique records.

Use a `with CommentsDownloader(api_key) as downloader:` block or call `downloader.close()` to release HTTP connections. HTTP requests verify TLS certificates, honor bounded rate-limit waits, and preserve HTTP error responses. Callers that use `get_requests_remaining` should handle `None` when quota headers are missing. Progress reporting uses Python's `regulations_public_comments` logger.

An incomplete pagination or retrieval failure may raise an exception with saved progress available through `get_download_failure`. The command-line tool returns a nonzero exit code on incomplete downloads. See [large and interrupted downloads](large-downloads.md) for details on streaming, retry behavior, and SQLite resume.

## Existing CSV and SQLite files

Existing files can be reused. Make a backup before a first 2.0 download if you need to retain the original export.

- SQLite retains the six header and detail tables, adds missing columns, and refreshes records by public ID while preserving their original `sqltime`.
- Header CSVs consolidate records by public ID. Detail CSVs append rows, so repeated exports can contain duplicate IDs. New columns are added to existing CSV headers, and quoted line breaks are preserved in comment text.
- The `rawAttributes` and `attachments` columns preserve more API data, and `attachmentLinks` retains the pipe-separated URLs. Review CSV consumers that assume a fixed set of columns or one physical line per record.
- For interrupted detail downloads, `resume=True` reuses eligible rows in a file-backed SQLite database used as the sole destination. Legacy rows without saved detail attributes are fetched again.

See [CSV and SQLite exports](exports.md) and the [export column lists](export-columns.md) for the current schemas and write behavior.

## Examples and reference

The updated [examples](examples.md) demonstrate the installed package, filtered searches, and export workflows. See the [API reference](../documentation.html) for method signatures and the [2.0.0 release notes](https://github.com/willjobs/regulations-public-comments/releases/tag/2.0.0) for the full release summary.
