# Regulations.gov public comment tools

Explore public comments in the browser, or use the command-line and Python tools to download and analyze Regulations.gov data. [Browse the documentation](https://willjobs.com/regulations-public-comments/docs/).

## Public Comment Explorer

[Open the Public Comment Explorer](https://willjobs.com/regulations-public-comments/) to browse and analyze public comments in your browser. Browse activity and text patterns across observed discussions, open a published analysis or the key-free example, import a CSV or JSON export, or load the comments for a Regulations.gov docket.

Comments load without an API key from the [Mirrulations](https://registry.opendata.aws/mirrulations/) archive, a public copy of Regulations.gov. The archive can lag behind, so it may miss new comments or still show ones that have since been changed or withdrawn. Regulations.gov is the official source. With your own API key you can check a loaded collection against it, or collect from it directly.

- When were comments posted, and when did submissions peak?
- How many submissions repeat the same wording, and what do those messages say?
- What topics appear in the comments, and which submissions illustrate them?
- Which comments match a search phrase, topic, or organization?

Featured analyses read the submitted text of every comment followed by the text of its public attachments from [Mirrulations](https://registry.opendata.aws/mirrulations/). Scanned pages and images are not read. You can also [download mirrored attachment files yourself](docs/examples.md#how-do-i-download-comment-attachments).

[Local setup and usage](web/README.md) · [Launch and deployment](docs/explorer-launch.md)

## Command-line and Python tools

Use the `regulations-public-comments` package to download comments, documents, and dockets, export records to CSV or SQLite, and analyze comment text in Python. The CLI can also save public comment attachments from Mirrulations during a comment download or from an existing export. [Download examples](docs/examples.md#how-do-i-download-comment-attachments)

The CLI and Python package can also read comments from the Mirrulations archive, without an API key, with `--source mirrulations`. The API is the official source, and the archive can lag behind it. [Downloading from Mirrulations](docs/examples.md#can-i-download-comments-without-an-api-key)

### Guides and reference

- [Examples](docs/examples.md) and [Jupyter notebook](examples/Examples.ipynb)
- [CSV and SQLite exports](docs/exports.md)
- [Large and interrupted downloads](docs/large-downloads.md)
- [API reference](https://willjobs.com/regulations-public-comments/documentation.html)
- [Skill for Codex and Claude Code](docs/agent-skill.md)

### Python analytics

Start with three sample comments or analyze your own CSV export. The quick start covers
installation from PyPI and a one-command download for the optional local text model.
[Analytics quick start](docs/analytics.md) · [Advanced reference](docs/analytics-reference.md)

### Quick start

With Python 3.11 through 3.14, install from PyPI in a virtual environment.

```sh
python -m pip install regulations-public-comments
```

See [Installation](docs/installation.md) for uv, Windows setup, and editable installs. Upgrading from 1.x? See the [migration guide](docs/migration.md). [PyPI project](https://pypi.org/project/regulations-public-comments/)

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

## Project background

This code came about as the result of a final project for a course I took at UMass Amherst ("Text as Data"). The results are in the [public comments project](https://github.com/willjobs/public-comments-project) repo, including the final poster and milestone blog posts.

I wrote it to make it easier to query Regulations.gov and save the data to a CSV or SQLite database. The [official API documentation](https://open.gsa.gov/api/regulationsgov/) describes the available filters. I also wrote up [what the API returns and how to parse it yourself](https://github.com/willjobs/public-comments-project/blob/main/blogposts/post2/README.md).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests, documentation builds, and API cassettes.
