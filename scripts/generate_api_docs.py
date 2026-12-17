"""Refresh the API reference from the installed project's docstrings."""

from html import escape
from pathlib import Path
from pydoc import plaintext, render_doc

import regulations_public_comments as api


def render_section(name: str, item: type) -> str:
    reference = "\n".join(
        line.rstrip() for line in render_doc(item, renderer=plaintext).splitlines()
    )
    return f'<section id="{name}"><h2>{name}</h2><pre>{escape(reference)}</pre></section>'


if __name__ == "__main__":
    sections = "\n".join(
        render_section(name, item)
        for name in api.__all__
        if isinstance(item := getattr(api, name), type)
    )
    destination = Path(__file__).resolve().parents[1] / "documentation.html"
    destination.write_text(
        f"""<!DOCTYPE html>
<html lang="en">
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Regulations.gov downloader API reference</title>
<style>
body {{ font: 1rem/1.6 system-ui, sans-serif; margin: 2rem auto; max-width: 68rem; padding: 0 1rem; }}
pre {{ background: #f4f6f8; padding: 1rem; overflow-x: auto; }}
</style>
<h1>Regulations.gov downloader API reference</h1>
<p>Generated from the Python package docstrings. See the <a href="README.md">README</a> for usage.</p>
{sections}
</html>
""",
        encoding="utf8",
    )
