# Installation

## Install with pip

Use Python 3.11 through 3.14. Create a virtual environment and install the package from PyPI. [PyPI project](https://pypi.org/project/regulations-public-comments/)

```sh
python -m venv .venv
source .venv/bin/activate
python -m pip install regulations-public-comments
```

On Windows PowerShell, use `.\.venv\Scripts\Activate.ps1` in place of the `source` command.

To pin a release, use a requirement such as `regulations-public-comments==3.0.1`.

## Install with uv

Install the CLI from PyPI in an isolated environment. [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/)

```sh
uv tool install regulations-public-comments
regulations-public-comments --help
```

If your shell cannot find the command, run `uv tool update-shell` and open a new terminal.

To use the library in an existing uv project, run `uv add regulations-public-comments`. To install it into a virtual environment without adding it to a project, run `uv pip install regulations-public-comments`.

## Install the analytics tools

Install the optional `analytics` extra to find repeated wording, search comments, and explore topics. [Analytics quick start](analytics.md)

```sh
python -m pip install "regulations-public-comments[analytics]"
```

## Set your API key

[Get a Regulations.gov API key](https://open.gsa.gov/api/regulationsgov/#getting-started) for bulk downloads. `DEMO_KEY` works for small experiments.

```sh
regulations-public-comments --key DEMO_KEY --document FDA-2009-N-0501-0012
```

The CLI writes a CSV named after the docket or document in the current directory. You can set `REGULATIONS_GOV_API_KEY` and omit `--key` to keep your key out of the command line. An explicit `--key` takes precedence.

To use an `.env` file, put `REGULATIONS_GOV_API_KEY=DEMO_KEY` on its own line. Replace the demo key with your own key for bulk downloads. The CLI reads its process environment, so use `--env-file` to load the file with uv.

```sh
uvx --env-file .env regulations-public-comments --docket FDA-2021-N-0270
```

## Existing checkouts

To work on the source, run `uv sync` from a clone or use `python -m pip install -e .` in a virtual environment to pick up local edits. [Development setup](../CONTRIBUTING.md)

After installing the package, existing source checkouts can still use `from comments_downloader import CommentsDownloader` or run `python comments_downloader.py` from the checkout. Use the package import and installed command in new code.

See the [migration guide](migration.md) for changes to Python requirements, download results, and existing exports when upgrading from 1.x.
