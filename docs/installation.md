# Installation

## Install with pip

Use Python 3.11 through 3.14. From a clone, create a virtual environment and install the package with pip.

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
python -m pip install git+https://github.com/willjobs/regulations-public-comments.git@2.0.0
```

## Install with uv

Install uv, then clone the repo and set up the project's virtual environment. [uv installation guide](https://docs.astral.sh/uv/getting-started/installation/)

```sh
git clone https://github.com/willjobs/regulations-public-comments.git
cd regulations-public-comments
uv sync
uv run regulations-public-comments --help
```

To install the CLI directly from GitHub so you can run it outside the checkout, use:

```sh
uv tool install git+https://github.com/willjobs/regulations-public-comments.git@2.0.0
regulations-public-comments --help
```

If your shell cannot find the command, run `uv tool update-shell` and open a new terminal.

The direct installation commands use the `2.0.0` release tag for reproducibility. Omit `@2.0.0` to install from the default branch instead.

## Install the analytics tools

Install the optional analytics extras to find repeated wording, search comments, and explore
topics. [Analytics quick start](analytics.md)

## Set your API key

[Get a Regulations.gov API key](https://open.gsa.gov/api/regulationsgov/#getting-started) for bulk downloads. `DEMO_KEY` works for small experiments.

```sh
regulations-public-comments --key DEMO_KEY --document FDA-2009-N-0501-0012
```

The CLI writes a CSV named after the docket or document in the current directory. You can set `REGULATIONS_GOV_API_KEY` and omit `--key` to keep your key out of the command line. An explicit `--key` takes precedence.

Copy [`.env.example`](../.env.example) to `.env` to try the public `DEMO_KEY`. Replace it with your own key for bulk downloads. Git ignores `.env`. The CLI reads its process environment, so use `--env-file` to load the file with uv.

```sh
uv run --env-file .env regulations-public-comments --docket FDA-2021-N-0270
```

## Existing checkouts

After installing the package, existing source checkouts can still use `from comments_downloader import CommentsDownloader` or run `python comments_downloader.py` from the checkout. Use the package import and installed command in new code.

See the [migration guide](migration.md) for changes to Python requirements, download results, and existing exports when upgrading from 1.x.
