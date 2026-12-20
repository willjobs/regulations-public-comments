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

Regenerate the API reference and export column lists with `uv run python scripts/generate_api_docs.py`. CI checks both files with the same command and `--check`.

Build the GitHub Pages site locally with `uv run --locked --with mistune==3.4.0 python scripts/build_docs_site.py _site`. GitHub Actions builds it on pull requests and publishes it after changes land on `master`. The repository's Pages source is GitHub Actions. To run the optional live smoke test, set `REGULATIONS_GOV_API_KEY` and run `REGULATIONS_RUN_LIVE_TESTS=1 uv run pytest -m live`. This sends one request to Regulations.gov. CI uses the recorded fixtures.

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
