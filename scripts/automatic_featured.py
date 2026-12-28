"""Package, validate and stage featured snapshots."""

import hashlib
import html
import json
import re
import zipfile
from datetime import UTC, date, datetime, timedelta

import social_images
from discovery_assets import MAX_FEATURED_PACKAGE, MAX_SNAPSHOT, read_member
from refresh_discovery import DOCUMENT_ID

MAX_FEATURED = 5
SITE_URL = "https://willjobs.com/regulations-public-comments/"
MAX_AGE = timedelta(days=14)


def iso_date(value):
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def valid_posted_counts(value, total):
    if not isinstance(value, list) or not all(
        isinstance(pair, list)
        and len(pair) == 2
        and iso_date(pair[0])
        and type(pair[1]) is int
        and pair[1] > 0
        for pair in value
    ):
        return False
    days = [day for day, _ in value]
    return days == sorted(set(days)) and sum(count for _, count in value) == total


def valid_official_status(value, document):
    if (
        not isinstance(value, dict)
        or not value.keys() <= {"documentType", "commentEnd", "laterRule"}
        or not isinstance(value.get("documentType"), str)
        or not value["documentType"].strip()
        or len(value["documentType"]) > 100
        or ("commentEnd" in value and not iso_date(value["commentEnd"]))
    ):
        return False
    if "laterRule" not in value:
        return True
    rule = value["laterRule"]
    return (
        isinstance(rule, dict)
        and rule.keys() == {"id", "title", "posted"}
        and isinstance(rule["id"], str)
        and bool(DOCUMENT_ID.fullmatch(rule["id"]))
        and rule["id"].startswith(document.rsplit("-", 1)[0] + "-")
        and isinstance(rule["title"], str)
        and 0 < len(rule["title"].strip())
        and len(rule["title"]) <= 500
        and iso_date(rule["posted"])
    )


def valid_optional_fields(dataset, document):
    """Check the optional sampling and docket fields that newer snapshots carry."""
    total = dataset["provenance"].get("sourceTotal")
    return (
        dataset["provenance"].get("sampling", "random") == "random"
        and ("sampling" not in dataset["provenance"] or type(total) is int)
        and (
            "postedCounts" not in dataset
            or type(total) is int
            and valid_posted_counts(dataset["postedCounts"], total)
        )
        and (
            "officialStatus" not in dataset
            or valid_official_status(dataset["officialStatus"], document)
        )
    )


def with_status(asset, status):
    """Update the docket status of a prepared snapshot without repeating its analysis."""
    entry, raw = asset
    if not status:
        return asset
    snapshot = json.loads(raw)
    if snapshot["dataset"].get("officialStatus") == status:
        return asset
    snapshot["dataset"]["officialStatus"] = status
    updated = encode(snapshot)
    if len(updated) > MAX_SNAPSHOT:
        return asset
    return {**entry, "sha256": hashlib.sha256(updated).hexdigest()}, updated


def recently(value, now, max_age=MAX_AGE):
    try:
        return now - max_age <= datetime.fromisoformat(value) <= now
    except (TypeError, ValueError):
        return False


def agency_first(items, total, name, agency):
    """Prefer a larger published corpus and spread coverage across agencies."""
    remaining = sorted(items, key=lambda item: (-total(item), name(item)))
    agencies = set()
    ordered = []
    for item in list(remaining):
        if agency(item) not in agencies:
            agencies.add(agency(item))
            ordered.append(item)
            remaining.remove(item)
    return ordered + remaining


def published_total(asset):
    return asset[0].get("sourceTotal", asset[0]["records"])


def load_package(
    path,
    *,
    max_entries=MAX_FEATURED,
    max_age=MAX_AGE,
    max_size=MAX_FEATURED_PACKAGE,
    max_manifest=32_000,
):
    """Read the verified assets of a package, leaving out any not verified recently."""
    if not path.is_file():
        return []
    if path.stat().st_size > max_size:
        raise ValueError("Oversized featured package")
    with zipfile.ZipFile(path) as archive:
        manifest = json.loads(read_member(archive, "featured.json", max_manifest))
        datasets = manifest["datasets"]
        verified = datetime.fromisoformat(manifest["verifiedAt"])
        now = datetime.now(UTC)
        if manifest["schemaVersion"] != 1 or len(datasets) > max_entries:
            raise ValueError("Invalid featured package manifest")
        if not now - max_age <= verified <= now:
            return []
        assets = []
        ids = set()
        for entry in datasets:
            document, key, digest = entry["document"], entry["id"], entry["sha256"]
            if (
                not DOCUMENT_ID.fullmatch(document)
                or key != document.lower()
                or len(key) > 64
                or key in ids
                or not re.fullmatch(r"[0-9a-f]{64}", digest)
            ):
                raise ValueError("Invalid featured package entry")
            ids.add(key)
            raw = read_member(archive, f"featured/{key}-{digest}.json", MAX_SNAPSHOT)
            if hashlib.sha256(raw).hexdigest() != digest:
                raise ValueError("Featured snapshot checksum mismatch")
            snapshot = json.loads(raw)
            dataset = snapshot["dataset"]
            if (
                snapshot["schemaVersion"] != 1
                or dataset["origin"] != "snapshot"
                or dataset["source"] != f"https://www.regulations.gov/document/{document}"
                or dataset["title"] != entry["title"]
                or dataset["snapshot"] != entry["date"]
                or not 1 <= len(dataset["records"]) == entry["records"] <= 500
                or entry.get("sourceTotal") != dataset["provenance"].get("sourceTotal")
                or not valid_optional_fields(dataset, document)
            ):
                raise ValueError("Featured snapshot metadata mismatch")
            # Older packages record only when the whole package was verified.
            entry.setdefault("verifiedAt", manifest["verifiedAt"])
            if recently(entry["verifiedAt"], now, max_age):
                assets.append((entry, raw))
        return assets


def encode(snapshot):
    return json.dumps(snapshot, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def package_entry(document, agency, snapshot, raw, fingerprint, insight):
    dataset = snapshot["dataset"]
    return {
        "id": document.lower(),
        "document": document,
        "title": dataset["title"],
        "agency": agency,
        "date": dataset["snapshot"],
        "records": len(dataset["records"]),
        **(
            {"sourceTotal": dataset["provenance"]["sourceTotal"]}
            if "sourceTotal" in dataset["provenance"]
            else {}
        ),
        "insight": insight,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "inputFingerprint": fingerprint,
        "verifiedAt": datetime.now(UTC).isoformat(),
    }


def write_package(destination, assets):
    temporary = destination.with_suffix(".tmp")
    with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr(
            "featured.json",
            encode(
                {
                    "schemaVersion": 1,
                    "verifiedAt": datetime.now(UTC).isoformat(),
                    "datasets": [entry for entry, _ in assets],
                }
            ),
        )
        for entry, raw in assets:
            archive.writestr(f"featured/{entry['id']}-{entry['sha256']}.json", raw)
    temporary.replace(destination)


def social_image(entry, directory):
    """Draw the analysis image into its page's directory and return its version, if possible."""
    try:
        image = social_images.analysis_card(entry)
        (directory / "social.png").write_bytes(image)
    except Exception as error:  # Any drawing problem must leave the rest of the site intact.
        print(
            f"::warning::Using the site image for {entry['id']} ({type(error).__name__}: {error})."
        )
        return None
    return hashlib.sha256(image).hexdigest()[:12]


def analysis_page(entry, image_version=None):
    """A static address with its own title and description that forwards to the analysis.

    It shows the analysis image when one was drawn, and otherwise the site image.
    """
    title = html.escape(f"{entry['title']} | Public Comment Explorer")
    description = html.escape(entry["insight"])
    canonical = f"{SITE_URL}analyses/{entry['id']}/"
    target = html.escape(f"../../?data=snapshot&featured={entry['id']}")
    image, alt = f"{SITE_URL}social.png", html.escape(social_images.SITE_ALT)
    if image_version:
        image = f"{canonical}social.png?v={image_version}"
        alt = html.escape(f"{entry['title']}. {entry['insight']}")
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{description}">
<meta property="og:type" content="website">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{description}">
<meta property="og:url" content="{canonical}">
<meta property="og:image" content="{image}">
<meta property="og:image:width" content="{social_images.WIDTH}">
<meta property="og:image:height" content="{social_images.HEIGHT}">
<meta property="og:image:alt" content="{alt}">
<meta name="twitter:card" content="summary_large_image">
<link rel="icon" href="../../favicon.svg" type="image/svg+xml">
<link rel="icon" href="../../favicon-32.png" type="image/png" sizes="32x32">
<link rel="apple-touch-icon" href="../../apple-touch-icon.png">
<link rel="canonical" href="{canonical}">
<meta http-equiv="refresh" content="0; url={target}">
</head>
<body>
<p><a href="{target}">Open this analysis in Public Comment Explorer</a></p>
</body>
</html>
"""


def comment_deadline(raw):
    """The feed field for the official comment deadline, when the snapshot has one."""
    end = json.loads(raw)["dataset"].get("officialStatus", {}).get("commentEnd")
    return {"commentEnd": end} if end else {}


def stage(package, public, **limits):
    stage_assets(load_package(package, **limits), public)


def stage_assets(assets, public):
    """Write the snapshots, their link pages and the feed for loaded package assets."""
    if not assets:
        return
    directory = public / "featured"
    directory.mkdir(parents=True, exist_ok=True)
    for entry, raw in assets:
        (directory / f"{entry['id']}-{entry['sha256']}.json").write_bytes(raw)
        page = public / "analyses" / entry["id"]
        page.mkdir(parents=True, exist_ok=True)
        version = social_image(entry, page)
        (page / "index.html").write_text(analysis_page(entry, version), encoding="utf-8")
    (public / "featured.json").write_bytes(
        encode(
            {
                "schemaVersion": 1,
                "datasets": [
                    {
                        key: value
                        for key, value in entry.items()
                        if key not in ("inputFingerprint", "verifiedAt", "commentEnd")
                    }
                    | comment_deadline(raw)
                    | {"page": f"analyses/{entry['id']}/"}
                    for entry, raw in assets
                ],
            }
        )
    )
