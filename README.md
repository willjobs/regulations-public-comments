# Downloading public comment data from Regulations.gov

Download public comments, documents, and dockets from Regulations.gov. [Browse the documentation](https://willjobs.com/regulations-public-comments/docs/).

- [Examples](docs/examples.md) and [Jupyter notebook](examples/Examples.ipynb)
- [CSV and SQLite exports](docs/exports.md)
- [Large and interrupted downloads](docs/large-downloads.md)
- [API reference](https://willjobs.com/regulations-public-comments/documentation.html)
- [Skill for Codex and Claude Code](docs/agent-skill.md)

## Public Comment Explorer

Explore repeated messages, topics, and original records in a browser. Open the key-free example, import a CSV or JSON file, or collect public records from Regulations.gov. [Open Explorer](https://willjobs.com/regulations-public-comments/) · [Local build and usage](web/README.md) · [Launch and deployment](docs/explorer-launch.md)

## Python analytics

Start with three sample comments or analyze your own CSV export. The quick start covers
installation directly from GitHub and a one-command download for the optional local text model.
[Analytics quick start](docs/analytics.md) · [Advanced reference](docs/analytics-reference.md)

## Quick start

With Git and Python 3.11 through 3.14, run this in a virtual environment:

```sh
python -m pip install git+https://github.com/willjobs/regulations-public-comments.git@2.0.0
```

See [Installation](docs/installation.md) for uv, Windows setup, and editable installs. Upgrading from 1.x? See the [migration guide](docs/migration.md).

If you have a document ID, you can download its comments from the command line:

```sh
regulations-public-comments --key DEMO_KEY --document FDA-2009-N-0501-0012
```

This writes `FDA-2009-N-0501-0012.csv` in the current directory. Use `--docket` with a docket ID to download comments across its documents. For bulk downloads, [get an API key](https://open.gsa.gov/api/regulationsgov/#getting-started), set `REGULATIONS_GOV_API_KEY`, and omit `--key`.

If you’re working in Python, you can write the comments to SQLite and check whether the download completed:

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    summary = downloader.gather_comments_by_document(
        "FDA-2009-N-0501-0012", db_filename="comments.db"
    )

print(len(summary.collected_ids), "comments collected")
print("Complete:", summary.complete)
```

The comment text is in the `comment` column of `comments_detail`. See the [examples guide](docs/examples.md) for multiple dockets, filtered searches, and the [Jupyter notebook](examples/Examples.ipynb).

## What is this?

This code came about as the result of a final project for a course I took at UMass Amherst ("Text as Data"). The results are in the [public comments project](https://github.com/willjobs/public-comments-project) repo, including the final poster and milestone blog posts.

I wrote it to make it easier to query Regulations.gov and save the data to a CSV or SQLite database. The [official API documentation](https://open.gsa.gov/api/regulationsgov/) describes the available filters. I also wrote up [what the API returns and how to parse it yourself](https://github.com/willjobs/public-comments-project/blob/main/blogposts/post2/README.md).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests, documentation builds, and API cassettes.
