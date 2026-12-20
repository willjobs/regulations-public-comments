"""Download the pinned model for local text search and topic analysis."""

import argparse
from collections.abc import Sequence
from pathlib import Path
from tempfile import NamedTemporaryFile

import requests

from .embeddings import (
    _MINILM_CHECKSUMS,
    MINILM_REPOSITORY,
    MINILM_REVISION,
    _default_minilm_directory,
    _matches_model_checksum,
)


def _ensure_asset(destination: Path, filename: str, checksum: str) -> None:
    target = destination / filename
    try:
        if _matches_model_checksum(target, checksum):
            return
    except FileNotFoundError:
        pass

    target.parent.mkdir(parents=True, exist_ok=True)
    url = f"https://huggingface.co/{MINILM_REPOSITORY}/resolve/{MINILM_REVISION}/{filename}"
    print(f"Downloading {filename}…", flush=True)
    with requests.get(url, stream=True, timeout=(10, 60)) as response:
        response.raise_for_status()
        # A temporary file beside the target permits atomic replacement, including on Windows.
        output = NamedTemporaryFile(dir=target.parent, delete=False)
        temporary = Path(output.name)
        try:
            with output:
                for block in response.iter_content(chunk_size=256 * 1024):
                    output.write(block)
            if not _matches_model_checksum(temporary, checksum):
                raise ValueError(f"Checksum mismatch for {filename}. Re-run setup to retry.")
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--directory",
        type=Path,
        help="Save files here instead of the default model cache in your home directory.",
    )
    args = parser.parse_args(argv)
    destination = (args.directory or _default_minilm_directory()).expanduser().resolve()
    try:
        for filename, checksum in _MINILM_CHECKSUMS.items():
            _ensure_asset(destination, filename, checksum)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Model setup failed: {exc}\n")
    print(f"MiniLM is ready at {destination}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
