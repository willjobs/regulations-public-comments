# Downloading public comment data from Regulations.gov

Download public comments, documents, and dockets from Regulations.gov. [Browse the documentation](https://willjobs.com/regulations-public-comments/).

- [Examples](docs/examples.md) and [Jupyter notebook](examples/Examples.ipynb)
- [CSV and SQLite exports](docs/exports.md)
- [Large and interrupted downloads](docs/large-downloads.md)
- [API reference](https://willjobs.com/regulations-public-comments/documentation.html)
- [Skill for Codex and Claude Code](docs/agent-skill.md)

## Quick start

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

See the [examples](docs/examples.md) to download comments for several dockets or documents, or to search by date and agency.

## What is this?

This code came about as the result of a final project for a course I took at UMass Amherst ("Text as Data"). The results are in the [public comments project](https://github.com/willjobs/public-comments-project) repo, including the final poster and milestone blog posts.

I wrote it to make it easier to query Regulations.gov and save the data to a CSV or SQLite database. The [official API documentation](https://open.gsa.gov/api/regulationsgov/) describes the available filters. I also wrote up [what the API returns and how to parse it yourself](https://github.com/willjobs/public-comments-project/blob/main/blogposts/post2/README.md).

## Development

See [CONTRIBUTING.md](CONTRIBUTING.md) for setup, tests, documentation builds, and API cassettes.
