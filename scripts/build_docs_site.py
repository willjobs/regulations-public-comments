"""Build the GitHub Pages site from the repository documentation."""

import re
from argparse import ArgumentParser
from html import escape, unescape
from pathlib import Path
from posixpath import relpath
from urllib.parse import urlsplit, urlunsplit

import mistune
from generate_api_docs import ROOT, render_reference, render_schema

REPOSITORY = "https://github.com/willjobs/regulations-public-comments"
PAGES = {
    "README.md": ("docs/index.html", "Quick start"),
    "docs/installation.md": ("docs/installation.html", "Installation"),
    "docs/analytics.md": ("docs/analytics.html", "Analytics quick start"),
    "docs/analytics-reference.md": ("docs/analytics-reference.html", "Analytics reference"),
    "docs/migration.md": ("docs/migration.html", "Migration from 1.x"),
    "docs/examples.md": ("docs/examples.html", "Examples"),
    "docs/exports.md": ("docs/exports.html", "Exports"),
    "docs/export-columns.md": ("docs/export-columns.html", "Export columns"),
    "docs/large-downloads.md": ("docs/large-downloads.html", "Large downloads"),
    "docs/explorer-launch.md": ("docs/explorer-launch.html", "Explorer launch"),
    "docs/agent-skill.md": ("docs/agent-skill.html", "Agent skill"),
    "documentation.html": ("documentation.html", "API reference"),
}


def icon_links(directory: str) -> str:
    """Link the Explorer's icons, which are published at the site root."""
    return "\n".join(
        f'<link rel="{rel}" href="{relpath(name, directory)}"{extra}>'
        for rel, name, extra in (
            ("icon", "favicon.svg", ' type="image/svg+xml"'),
            ("icon", "favicon-32.png", ' type="image/png" sizes="32x32"'),
            ("apple-touch-icon", "apple-touch-icon.png", ""),
        )
    )


class SiteRenderer(mistune.HTMLRenderer):
    def __init__(self, source: str, destination: str) -> None:
        super().__init__()
        self.source_dir = (ROOT / source).parent
        self.destination_dir = Path(destination).parent.as_posix()

    def link(self, text: str, url: str, title: str | None = None) -> str:
        parts = urlsplit(url)
        if parts.scheme or parts.netloc or not parts.path:
            return super().link(text, url, title)
        if parts.path.startswith("/"):
            raise ValueError(f"Use a relative path for {url}")

        target = (self.source_dir / parts.path).resolve()
        source_path = target.relative_to(ROOT).as_posix()
        if source_path in PAGES:
            path = relpath(PAGES[source_path][0], self.destination_dir)
            url = urlunsplit(parts._replace(path=path))
        elif target.exists():
            kind = "tree" if target.is_dir() else "blob"
            url = f"{REPOSITORY}/{kind}/master/{source_path}"
            if parts.fragment:
                url += f"#{parts.fragment}"
        else:
            raise ValueError(f"Missing documentation link target {url}")
        return super().link(text, url, title)

    def heading(self, text: str, level: int, **attrs: str) -> str:
        plain = unescape(re.sub(r"<[^>]*>", "", text))
        anchor = re.sub(r"[^\w -]", "", plain.lower()).replace(" ", "-")
        return super().heading(text, level, id=anchor)


def page_html(source: str, destination: str, title: str, markdown: str) -> str:
    render = mistune.create_markdown(
        renderer=SiteRenderer(source, destination),
        plugins=["table"],
    )
    directory = Path(destination).parent.as_posix()
    links = " · ".join(
        f'<a href="{relpath(path, directory)}">{label}</a>' for path, label in PAGES.values()
    )
    explorer = relpath(".", directory) + "/"
    links += f' · <a href="{explorer}">Public Comment Explorer</a>'
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} | Regulations.gov downloader</title>
{icon_links(directory)}
<style>
body {{ font: 1rem/1.6 system-ui, sans-serif; max-width: 54rem; margin: 2rem auto; padding: 0 1rem; }}
nav {{ padding-bottom: 1rem; border-bottom: 1px solid #ccd3db; }}
pre {{ overflow-x: auto; padding: 1rem; background: #f4f6f8; }}
table {{ border-collapse: collapse; }}
th, td {{ padding: .35rem .7rem; border: 1px solid #ccd3db; text-align: left; }}
</style>
</head>
<body>
<nav aria-label="Documentation">{links}</nav>
<main>{render(markdown)}</main>
</body>
</html>
"""


def main() -> None:
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    for source, (destination, title) in PAGES.items():
        path = args.output / destination
        path.parent.mkdir(parents=True, exist_ok=True)
        if source == "documentation.html":
            reference = render_reference(quick_start="docs/", guide_suffix=".html")
            content = reference.replace("</title>\n", f"</title>\n{icon_links('.')}\n", 1)
        else:
            markdown = (
                render_schema()
                if source == "docs/export-columns.md"
                else (ROOT / source).read_text(encoding="utf-8")
            )
            content = page_html(source, destination, title, markdown)
        path.write_text(content, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
