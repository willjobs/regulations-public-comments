# Repository instructions

Run the checks for the part of the repository you change before committing. Run both sets if a change affects both areas. Keep the lockfiles in sync with any dependency changes and report any checks you could not run.

## Python downloader, analytics, and shared contracts

Use Python 3.13 for the local lint and type-check pass. From the repository root:

```sh
uv sync --locked --extra analytics --python 3.13
uv run --no-sync ruff check .
uv run --no-sync ruff format --check .
uv run --no-sync mypy --python-version 3.13
uv run --no-sync python scripts/generate_api_docs.py --check
uv run --offline --no-sync pytest -m "not live" --cov=regulations_public_comments --cov-branch --cov-fail-under=90
```

Use `uv run --no-sync ruff format .` to apply Python formatting. CI runs the offline suite across its supported Python and OS matrix. For packaging changes, also run `uv build --no-sources`. For docs site changes, build the site using the command in [CONTRIBUTING.md](CONTRIBUTING.md). For changes to the analytics browser adapter or model/projection behavior, check the relevant parity and workload steps in [the analytics workflow](.github/workflows/analytics.yml).

## Public Comment Explorer frontend

Use Node 24 and Python 3.13, matching CI, with `uv` and `curl` available. From the repository root:

```sh
cd web
ONNXRUNTIME_NODE_INSTALL_CUDA=skip npm ci
npm run lint
npm run format:check
npm run check
npm test
npx playwright install chromium
npm run test:e2e
```

Use `npm run format` to apply frontend formatting. The Playwright suite builds the production bundle and serves it under a repository subpath. Set `EXPLORER_CHROMIUM` to use an existing Chromium binary. See [web/README.md](web/README.md) for local development and fixture guidance.

Before committing, review the staged diff and run `git diff --cached --check`. Use synthetic or sanitized fixtures and keep credentials and raw comment collections out of Git.

## Branches

Name branches with a type prefix and a meaningful suffix, such as `feat/add-mirror` or `fix/resume-after-timeout`. Never use a `claude/` prefix, including when a tool or session suggests one.
