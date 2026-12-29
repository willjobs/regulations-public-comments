# Regulations.gov public comment tools

Download public comments, documents, and dockets from Regulations.gov with a Python library or command-line tool. Export records to CSV or SQLite, resume large downloads, or use optional Python analytics to find repeated wording and explore topics.

## Install

Use Python 3.11 through 3.14 and install in a virtual environment.

```sh
python -m pip install regulations-public-comments
```

If you use uv, `uv tool install regulations-public-comments` installs the CLI in its own environment. [Installation guide](https://willjobs.com/regulations-public-comments/docs/installation.html)

## Download comments from the command line

This example uses the public demo key and writes `FDA-2009-N-0501-0012.csv` in the current directory.

```sh
regulations-public-comments --key DEMO_KEY --document FDA-2009-N-0501-0012
```

Use `--docket` with a public docket ID to collect comments across its documents. For bulk downloads, set `REGULATIONS_GOV_API_KEY` and omit `--key`. Use `--source mirrulations` to read from the public Mirrulations archive without an API key. The archive can lag behind the official source. [Get an API key](https://open.gsa.gov/api/regulationsgov/#getting-started) · [Download examples](https://willjobs.com/regulations-public-comments/docs/examples.html)

## Use the Python library

With `REGULATIONS_GOV_API_KEY` set, this example saves comments to SQLite and reports whether the download completed.

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    summary = downloader.gather_comments_by_document(
        "FDA-2009-N-0501-0012", db_filename="comments.db"
    )

print(f"Collected {len(summary.collected_ids)} comments. Complete: {summary.complete}")
```

The comment text is in `comments_detail.comment`. Use the library to stream rows, apply search filters, or inspect missing IDs after a partial download. [API reference](https://willjobs.com/regulations-public-comments/documentation.html) · [Large downloads and recovery](https://willjobs.com/regulations-public-comments/docs/large-downloads.html)

## Analyze comments in Python

Install the `analytics` extra to count submissions, group repeated wording, and search comments.

```sh
python -m pip install "regulations-public-comments[analytics]"
```

The `inference` extra adds support for a local model for semantic search and topic discovery. The `projection` extra adds UMAP for 2D topic maps. [Analytics quick start](https://willjobs.com/regulations-public-comments/docs/analytics.html)
