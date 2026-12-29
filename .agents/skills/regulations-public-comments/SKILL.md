---
name: regulations-public-comments
description: Download or inspect Regulations.gov dockets, documents, and public comments with this repository. Use for counts, filtered searches, CSV or SQLite exports, streaming rows, or resuming failed downloads.
---

# Using the Regulations.gov downloader

For package usage, install from PyPI in the user's Python environment with `python -m pip install regulations-public-comments`. For an isolated CLI install, use `uv tool install regulations-public-comments`. Use the checkout's development environment for work that changes source code.

Read [the examples](../../../docs/examples.md) for commands and Python calls, [the API reference](../../../documentation.html) for signatures, and [the export column list](../../../docs/export-columns.md) for SQL. [Installation guide](../../../docs/installation.md)

- Identify whether the user supplied a docket ID, document ID, or search filters. Pass public IDs to the docket and document helpers. A direct `filter[commentOnId]` query uses the document's internal `objectId`.
- Use the CLI for a single CSV. Use `gather_*` for explicit output paths or SQLite and `iter_*` to process rows in Python. Use `get_items_count` to size a filtered query before fetching details. Headers have search metadata. Fetch details for the `comment` text.
- The API is the official source and the default. `MirrulationsDownloader` or `--source mirrulations` reads the [Mirrulations](https://registry.opendata.aws/mirrulations/) archive without a key. Say that it can lag and may not reflect later withdrawals.
- Read `REGULATIONS_GOV_API_KEY` from the process environment for live requests. Ask for an ID or filters when the task depends on them. Use a registered key for bulk runs.
- For detail exports, report the output path and inspect `DownloadSummary.complete`, `missing_ids`, and `duplicate_ids` before describing the result. When an exception is raised, check `get_download_failure(error)` for saved progress.
- Check the destination before rerunning. Detail CSVs append, header CSVs keep the latest row per ID, and SQLite refreshes by ID. To resume to the same file-backed SQLite database, pass `resume=True` with SQLite as the only destination. Report reused IDs separately from newly collected IDs. See [large downloads](../../../docs/large-downloads.md).

To verify changes to a workflow, run the offline replay and resume tests with `uv run --offline --no-sync pytest tests/test_api_integration.py tests/test_streaming_and_resume.py` after installing the dev dependencies.
