"""Rebuild the typical word shares that standout words are scored against.

Reads one JSON file per document, named by document ID, that maps comment IDs to comment text.
Only shares of comments across several dockets are written, never comment text.
"""

import argparse
import json
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from regulations_public_comments.analytics import _words

OUTPUT = Path(_words.__file__).with_name("word_baseline.json")


def shares(path):
    return path.stem.rsplit("-", 1)[0], _words.word_shares(
        json.loads(path.read_text(encoding="utf-8")).values()
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("texts", type=Path, nargs="+", help="Folders of document files")
    parser.add_argument("--output", type=Path, default=OUTPUT)
    options = parser.parse_args()
    # The largest files go first so that the processes finish together.
    paths = sorted(
        (path for folder in options.texts for path in folder.glob("*.json")),
        key=lambda path: -path.stat().st_size,
    )
    dockets = defaultdict(list)
    with ProcessPoolExecutor(4) as pool:
        for docket, found in pool.map(shares, paths):
            dockets[docket].append(found)
    result = {
        "version": _words.WORDS_VERSION,
        "dockets": sorted(dockets),
        "shares": _words.combine_shares(dockets),
    }
    options.output.write_text(
        json.dumps(result, ensure_ascii=False, indent=0) + "\n", encoding="utf-8"
    )
    print(f"{len(dockets)} dockets, {len(result['shares']):,} terms")


if __name__ == "__main__":
    main()
