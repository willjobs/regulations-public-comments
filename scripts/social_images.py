"""Draw the 1200x630 images that shared links show.

Pillow is not a project dependency. The Pages workflow adds it for the staging step, and
without it, or without the Explorer's fonts, pages use the committed site image. Redraw
that image with:

    uv run --locked --with pillow==13.0.0 python scripts/social_images.py web/public/social.png
"""

import argparse
import importlib
import io
import re
from pathlib import Path

WIDTH, HEIGHT, MARGIN = 1200, 630, 72
AUBERGINE, CREAM, PEACH, APRICOT = "#2e0f33", "#fff4ea", "#ffd9b3", "#ffae5c"
SITE_NAME = "Public Comment Explorer"
SITE_ALT = "Public Comment Explorer: explore public comments on federal rules."
FONTS = Path(__file__).resolve().parent.parent / "web/node_modules/@fontsource-variable"
# The characters in the bundled "latin" font files. Others would be drawn as empty boxes.
LATIN = re.compile(
    "[\x20-\x7e\xa0-\xff\u0131\u0152\u0153\u02c6\u02da\u02dc\u2000-\u206f\u20ac\u2122\u2212]*"
)


def wrap(text, width, measure):
    """Break text into lines no wider than `width`, or return None if a word cannot fit."""
    lines = []
    # A share such as "(51%)" stays with the word before it.
    for word in re.split(r"\s+(?!\()", text.strip()):
        joined = f"{lines[-1]} {word}" if lines else word
        if lines and measure(joined) <= width:
            lines[-1] = joined
        elif measure(word) <= width:
            lines.append(word)
        else:
            return None
    return lines


def balanced(text, width, measure):
    """Wrap into as few lines as `width` allows, then even out their lengths."""
    lines = wrap(text, width, measure)
    while lines and width > 1:
        narrower = wrap(text, width - 10, measure)
        if not narrower or len(narrower) > len(lines):
            break
        width, lines = width - 10, narrower
    return lines


def clamp(text, width, max_lines, measure):
    """Wrap a title, ending the last allowed line with an ellipsis when there is more."""
    lines = balanced(text, width, measure)
    if lines and len(lines) <= max_lines:
        return lines
    words, lines = text.split(), [""]
    for index, word in enumerate(words):
        joined = f"{lines[-1]} {word}".strip()
        if measure(f"{joined}…") <= width:
            lines[-1] = joined
        elif len(lines) < max_lines and measure(f"{word}…") <= width:
            lines.append(word)
        else:
            break
    else:
        index = len(words)
    if index < len(words):
        lines[-1] = f"{lines[-1].rstrip('.,;:')}…"
    return lines


def fit(text, width, height, sizes, measure_at, leading=1.16):
    """The first of `sizes` at which the whole text fits the box, with its lines."""
    for size in sizes:
        lines = balanced(text, width, measure_at(size))
        if lines and len(lines) * size * leading <= height:
            return size, lines
    raise ValueError("Text does not fit the image")


def font(family, size, weight):
    truetype = importlib.import_module("PIL.ImageFont").truetype
    loaded = truetype(str(FONTS / family / "files" / f"{family}-latin-wght-normal.woff2"), size)
    loaded.set_variation_by_axes([weight])
    return loaded


def canvas():
    image = importlib.import_module("PIL.Image").new("RGB", (WIDTH, HEIGHT), AUBERGINE)
    draw = importlib.import_module("PIL.ImageDraw").Draw(image)
    # The favicon's speech bubble beside the site name.
    draw.rounded_rectangle((MARGIN, 58, MARGIN + 44, 90), radius=7, fill=APRICOT)
    draw.polygon([(MARGIN + 8, 86), (MARGIN + 8, 102), (MARGIN + 26, 88)], fill=APRICOT)
    for top, right in ((68, 34), (78, 26)):
        draw.rounded_rectangle((MARGIN + 10, top, MARGIN + right, top + 4), 2, fill=AUBERGINE)
    draw.text((MARGIN + 62, 87), SITE_NAME, font=font("fraunces", 32, 600), fill=CREAM, anchor="ls")
    return image, draw


def lines_at(draw, lines, top, face, leading, fill):
    """Draw lines from `top` and return the bottom of the last one."""
    for line in lines:
        draw.text((MARGIN, top + face.size * 0.9), line, font=face, fill=fill, anchor="ls")
        top += face.size * leading
    return top


def png(image):
    output = io.BytesIO()
    # A small palette keeps flat color and smooth text at a fraction of the size.
    image.quantize(64).save(output, "PNG", optimize=True)
    return output.getvalue()


def analysis_card(entry):
    """The image for one analysis: its title, headline finding, agency and comment count."""
    count = entry.get("sourceTotal", entry["records"])
    noun = "comment" if count == 1 else "comments"
    footer = " · ".join(filter(None, (entry.get("agency"), f"{count:,} {noun}")))
    title, insight = entry["title"], entry["insight"]
    if not LATIN.fullmatch(title + insight + footer):
        raise ValueError("Text needs characters the image fonts lack")
    image, draw = canvas()
    width = WIDTH - 2 * MARGIN
    face = font("figtree", 36, 600)
    top = lines_at(draw, clamp(title, width, 2, face.getlength), 142, face, 1.22, PEACH)
    size, lines = fit(
        insight,
        width,
        520 - top - 24,
        range(84, 39, -4),
        lambda size: font("fraunces", size, 600).getlength,
    )
    lines_at(draw, lines, top + 24, font("fraunces", size, 600), 1.16, CREAM)
    draw.rectangle((MARGIN, 532, MARGIN + 96, 537), fill=APRICOT)
    draw.text((MARGIN, 582), footer, font=font("figtree", 32, 600), fill=APRICOT, anchor="ls")
    return png(image)


def site_card():
    image, draw = canvas()
    face = font("fraunces", 80, 600)
    headline = ["Explore public comments", "on federal rules"]
    lines_at(draw, headline, 205, face, 1.16, CREAM)
    draw.rectangle((MARGIN, 450, MARGIN + 96, 455), fill=APRICOT)
    face = font("figtree", 32, 500)
    detail = "Posting dates, repeated wording, topics and the comments themselves."
    draw.text((MARGIN, 530), detail, font=face, fill=PEACH, anchor="ls")
    return png(image)


def main():
    parser = argparse.ArgumentParser(description="Redraw the committed site image.")
    parser.add_argument("output", type=Path)
    parser.parse_args().output.write_bytes(site_card())


if __name__ == "__main__":
    main()
