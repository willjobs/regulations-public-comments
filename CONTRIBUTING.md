# Contributing

See the [quick start](README.md#quick-start) for examples of using the downloader.

## Development

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run these commands from a clone.

```sh
uv sync --locked --extra analytics
uv run --no-sync ruff check .
uv run --no-sync ruff format .
uv run --no-sync mypy --python-version 3.13
uv run --offline --no-sync pytest
uv run --offline --no-sync pytest --cov=regulations_public_comments
```

The mypy command targets Python 3.13 for compatibility with the NumPy type stubs.

The test suite replays sanitized API recordings and uses mock responses. It runs without an API key and blocks network connections. To build a wheel and source distribution locally, run `uv build --no-sources`.

Regenerate the API reference and export column lists with `uv run python scripts/generate_api_docs.py`. CI checks both files with the same command and `--check`.

Build the documentation pages locally with `uv run --locked --with mistune==3.4.0 python scripts/build_docs_site.py _site`. GitHub Actions builds the documentation and the Explorer on pull requests and publishes them after changes land on `master`. To reproduce the combined artifact locally, build the Explorer and copy the contents of `web/dist/` into `_site/`. Open the Explorer from the root and follow **About**, then the documentation link, to `docs/`. [Explorer build instructions](web/README.md) · [Launch guide](docs/explorer-launch.md)

To run the optional live smoke test, set `REGULATIONS_GOV_API_KEY` and run `REGULATIONS_RUN_LIVE_TESTS=1 uv run pytest -m live`. This sends one request to Regulations.gov. CI uses the recorded fixtures.

The [notebooks](examples/) are optional. To run them, install Jupyter and pandas in an environment that also has the package installed. The historical [API experiments](examples/Tests.ipynb) make real API requests and can use substantial quota.

## API cassettes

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
