"""Carrying the library between workflow runs, with synthetic packages and no network."""

import hashlib
import io
import json
import os
import shutil
import sys
import time
import zipfile
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_library  # noqa: E402
import discovery_assets  # noqa: E402
import library_assets  # noqa: E402
import refresh_library  # noqa: E402
from automatic_featured import load_package, write_package  # noqa: E402

FIRST, SECOND, THIRD = (f"SYN-2025-000{n}-0001" for n in (1, 2, 3))
DOCKETS = [{"document": key, "agency": "SYN", "title": key} for key in (FIRST, SECOND, THIRD)]
BASE = "https://site.example/"


def ago(days):
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def asset(document, *, days=1, verified=False, total=2):
    dataset = {
        "origin": "snapshot",
        "source": f"https://www.regulations.gov/document/{document}",
        "title": document,
        "snapshot": ago(days)[:10],
        "records": [{"id": "SYN-1"}],
        "provenance": {"sourceTotal": total},
        "fullAnalysis": {"verified": ago(days)[:10]} if verified else {},
    }
    raw = json.dumps({"schemaVersion": 1, "dataset": dataset}).encode()
    entry = {
        "id": document.lower(),
        "document": document,
        "title": document,
        "agency": "SYN",
        "date": dataset["snapshot"],
        "records": 1,
        "sourceTotal": total,
        "insight": "Fictional.",
        "sha256": hashlib.sha256(raw).hexdigest(),
        "inputFingerprint": "synthetic",
        "verifiedAt": ago(days),
    }
    return entry, raw


def package(path, *assets):
    path.parent.mkdir(parents=True, exist_ok=True)
    write_package(path, list(assets))
    return path


def documents(path):
    return {entry["document"] for entry, _ in load_package(path, **build_library.LIBRARY_LIMITS)}


@pytest.fixture
def site(monkeypatch, tmp_path):
    """A published site served from a directory, with no artifacts unless a test adds them."""
    root = tmp_path / "site"
    root.mkdir()
    artifacts = []

    def download(url, destination, limit, *, redirects=False):
        source = root / url.removeprefix(BASE)
        if root.joinpath("broken").exists():
            raise ValueError("synthetic server error")
        if not source.is_file():
            return False
        shutil.copyfile(source, destination)
        return True

    monkeypatch.setattr(library_assets, "download", download)
    monkeypatch.setattr(
        library_assets,
        "trusted_artifacts",
        lambda *_: [(index, index) for index in range(len(artifacts))],
    )
    monkeypatch.setattr(
        library_assets,
        "artifact_archive",
        lambda index: zipfile.ZipFile(io.BytesIO(artifacts[index])),
    )
    monkeypatch.delenv("EXPLORER_FEATURED_SNAPSHOTS", raising=False)
    return root, artifacts


def artifact(path):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.write(path, "featured.zip")
    return buffer.getvalue()


def test_restore_falls_back_past_corrupt_and_expired_copies(site, tmp_path):
    root, artifacts = site
    good = package(tmp_path / "good.zip", asset(FIRST))
    stale = package(tmp_path / "stale.zip", asset(SECOND, days=60))
    destination = tmp_path / "out" / "featured.zip"
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert not destination.exists()

    artifacts.extend([b"not a zip", artifact(stale), artifact(good)])
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert documents(destination) == {FIRST}

    # With no usable artifact the published copy takes over.
    destination.unlink()
    artifacts[:] = [b"not a zip"]
    package(root / "library/featured.zip", asset(THIRD))
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert documents(destination) == {THIRD}


def test_restore_stops_when_the_published_copy_cannot_be_trusted(site, tmp_path):
    root, _ = site
    destination = tmp_path / "out" / "featured.zip"
    (root / "library").mkdir()
    (root / "library/featured.zip").write_bytes(b"truncated")
    with pytest.raises(zipfile.BadZipFile):
        library_assets.restore(destination, BASE + "library/featured.zip")
    (root / "broken").touch()
    with pytest.raises(ValueError, match="synthetic server error"):
        library_assets.restore(destination, BASE + "library/featured.zip")
    assert not destination.exists()


def test_restore_starts_from_the_first_library_only_before_one_is_published(
    site, tmp_path, monkeypatch
):
    root, artifacts = site
    destination = tmp_path / "out" / "featured.zip"
    seed = package(root / "seed.zip", asset(FIRST))
    monkeypatch.setattr(library_assets, "SEED_URL", BASE + "seed.zip")
    monkeypatch.setattr(library_assets, "SEED_SHA256", "0" * 64)
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert not destination.exists()

    digest = hashlib.sha256(seed.read_bytes()).hexdigest()
    monkeypatch.setattr(library_assets, "SEED_SHA256", digest)
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert documents(destination) == {FIRST}

    package(root / "library/featured.zip", asset(SECOND))
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert documents(destination) == {SECOND}
    artifacts.append(artifact(package(tmp_path / "third.zip", asset(THIRD))))
    library_assets.restore(destination, BASE + "library/featured.zip")
    assert documents(destination) == {THIRD}


def publish(root, *assets):
    """Put analyses on the fake site the way an earlier deployment would."""
    from automatic_featured import stage_assets

    stage_assets(list(assets), root)


def dockets_file(tmp_path, dockets=DOCKETS):
    path = tmp_path / "dockets.json"
    path.write_text(json.dumps(dockets), encoding="utf-8")
    return path


def feed(public):
    return [
        row["document"] for row in json.loads((public / "featured.json").read_bytes())["datasets"]
    ]


def test_stage_keeps_published_analyses_until_the_library_has_them(site, tmp_path):
    root, _ = site
    unlisted = "SYN-2025-0009-0001"
    publish(root, asset(FIRST), asset(SECOND), asset(unlisted))
    dockets = dockets_file(tmp_path)
    public = tmp_path / "first"
    library_assets.stage(tmp_path / "missing.zip", public, base=BASE, dockets=dockets)
    assert feed(public) == [FIRST, SECOND, unlisted]
    assert (public / f"analyses/{FIRST.lower()}/index.html").is_file()
    assert not (public / "library").exists()

    library = package(tmp_path / "library.zip", asset(FIRST, total=9))
    public = tmp_path / "second"
    library_assets.stage(library, public, base=BASE, dockets=dockets)
    assert feed(public) == [FIRST, SECOND]
    assert (public / "library/featured.zip").read_bytes() == library.read_bytes()
    rows = json.loads((public / "featured.json").read_bytes())["datasets"]
    assert rows[0]["sourceTotal"] == 9
    assert all(row["page"] == f"analyses/{row['id']}/" for row in rows)

    # Removing a docket takes it off the site at the next deployment.
    public = tmp_path / "third"
    library_assets.stage(library, public, base=BASE, dockets=dockets_file(tmp_path, DOCKETS[1:]))
    assert feed(public) == [SECOND]


def test_stage_lists_the_official_comment_deadline(site, tmp_path):
    from automatic_featured import with_status

    root, _ = site
    status = {"documentType": "Proposed Rule", "commentEnd": "2024-07-22"}
    library = package(tmp_path / "library.zip", with_status(asset(FIRST), status))
    publish(root, with_status(asset(SECOND), {**status, "commentEnd": "2025-01-14"}))
    library_assets.stage(library, tmp_path / "public", base=BASE, dockets=dockets_file(tmp_path))
    rows = json.loads((tmp_path / "public/featured.json").read_bytes())["datasets"]
    assert [row.get("commentEnd") for row in rows] == ["2024-07-22", "2025-01-14"]

    # The snapshot decides, so a deadline that it no longer has is not kept from the older feed.
    entry, raw = asset(SECOND)
    publish(tmp_path / "bare", asset(FIRST), ({**entry, "commentEnd": "2025-01-14"}, raw))
    rows = json.loads((tmp_path / "bare/featured.json").read_bytes())["datasets"]
    assert not any("commentEnd" in row for row in rows)


def test_stage_ignores_altered_or_old_published_analyses(site, tmp_path):
    root, _ = site
    publish(root, asset(FIRST), asset(SECOND, days=60))
    next((root / "featured").glob(f"{FIRST.lower()}-*")).write_text("{}", encoding="utf-8")
    public = tmp_path / "public"
    library_assets.stage(tmp_path / "none.zip", public, base=BASE, dockets=dockets_file(tmp_path))
    assert not (public / "featured.json").exists()


@pytest.fixture
def builder(monkeypatch):
    """Replace the analysis of one docket, keeping the real packaging."""
    calls, failing = [], set()

    def build_entry(docket, previous, **options):
        document = docket["document"]
        calls.append(document)
        if document in failing:
            raise ValueError("synthetic docket failure")
        return asset(document, days=0), {}

    monkeypatch.setattr(build_library, "build_entry", build_entry)
    return calls, failing


def snapshots(path):
    return {
        entry["document"]: (entry, json.loads(raw)["dataset"])
        for entry, raw in load_package(path, **build_library.LIBRARY_LIMITS)
    }


def test_refresh_saves_each_docket_and_keeps_failed_ones(tmp_path, builder):
    calls, failing = builder
    library = package(tmp_path / "featured.zip", asset(FIRST, days=2), asset(SECOND, days=9))
    failing.add(SECOND)
    before = snapshots(library)
    done, failed, _ = refresh_library.refresh(library, DOCKETS)
    assert calls == [THIRD, SECOND, FIRST]
    assert (done, failed) == ([THIRD, FIRST], [SECOND])
    after = snapshots(library)
    assert after[SECOND] == before[SECOND]
    assert set(after) == {FIRST, SECOND, THIRD}
    assert list(tmp_path.iterdir()) == [library]


def test_dockets_that_will_not_fit_are_deferred_to_the_next_run(tmp_path, builder, monkeypatch):
    calls, _ = builder
    library = package(tmp_path / "featured.zip", asset(FIRST, days=9))
    ticks = iter([0, 0, 500, 500])
    done, failed, deferred = refresh_library.refresh(
        library, DOCKETS, seconds=520, clock=lambda: next(ticks)
    )
    assert (done, failed, deferred) == ([SECOND], [], [THIRD, FIRST])
    assert documents(library) == {FIRST, SECOND}

    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    refresh_library.report(done, failed, deferred)
    assert "1 dockets, 0 failed, 2 deferred" in summary.read_text(encoding="utf-8")
    assert "The next run takes them up" in summary.read_text(encoding="utf-8")

    # The next run starts with what was left out.
    calls.clear()
    refresh_library.refresh(library, DOCKETS)
    assert calls == [THIRD, FIRST, SECOND]


def test_order_puts_priority_before_size_and_the_largest_first_within_a_day():
    fourth = "SYN-2025-0004-0001"
    dockets = [*DOCKETS, {**DOCKETS[0], "document": fourth}]
    assets = {FIRST: asset(FIRST, days=2), SECOND: asset(SECOND, days=9)}
    sizes = {FIRST: 900, SECOND: 5, THIRD: 10, fourth: 20}
    order = refresh_library.build_order(dockets, assets, sizes)
    assert [d["document"] for d in order] == [fourth, THIRD, SECOND, FIRST]
    assets[SECOND][0]["verifiedAt"] = assets[FIRST][0]["verifiedAt"]
    order = refresh_library.build_order(dockets, assets, sizes)
    assert [d["document"] for d in order] == [fourth, THIRD, FIRST, SECOND]


def test_processes_are_limited_by_cpus_and_memory():
    gigabyte = 1024**3
    assert refresh_library.worker_count(4, 15 * gigabyte) == 4
    assert refresh_library.worker_count(8, 10 * gigabyte) == 3
    assert refresh_library.worker_count(4, gigabyte) == 1
    assert refresh_library.worker_count() >= 1


def parallel_entries(count):
    from .test_build_library import ENTRY

    return [{**ENTRY, "document": f"SYN-2025-000{n}-0001"} for n in range(1, count + 1)]


def test_parallel_builds_survive_a_killed_and_a_failing_worker(tmp_path, monkeypatch):
    pytest.importorskip("sklearn")
    from .parallel_fakes import CrashingS3, environment_provider
    from .test_build_library import docket_files

    entries = parallel_entries(4)
    files = {}
    for number, entry in enumerate(entries):
        files |= docket_files(entry, repeats=30 + number)
    mirror = CrashingS3(files, killed="SYN-2025-0002", broken="SYN-2025-0003")
    monkeypatch.setenv("REGULATIONS_GOV_API_KEY", "synthetic")
    library = tmp_path / "featured.zip"
    done, failed, deferred = refresh_library.refresh(
        library, entries, mirror=mirror, provider=environment_provider, jobs=2
    )
    assert sorted(done) == [entries[0]["document"], entries[3]["document"]]
    assert sorted(failed) == [entries[1]["document"], entries[2]["document"]]
    assert deferred == [] and documents(library) == set(done)
    # The parent keeps its own settings.
    assert os.environ["REGULATIONS_GOV_API_KEY"] == "synthetic"
    assert list(tmp_path.iterdir()) == [library]

    # A later run reuses what was saved without starting a process for it.
    started = []
    monkeypatch.setattr(refresh_library, "start_worker", lambda *args: started.append(args))
    done, failed, _ = refresh_library.refresh(library, [entries[0]], mirror=mirror, jobs=2)
    assert (done, failed, started) == ([entries[0]["document"]], [], [])


def test_workers_still_running_at_the_time_limit_are_stopped(tmp_path):
    from .parallel_fakes import StalledS3, environment_provider
    from .test_build_library import docket_files

    entries = parallel_entries(2)
    mirror = StalledS3(docket_files(entries[0]) | docket_files(entries[1]))
    library = tmp_path / "featured.zip"
    started = time.monotonic()
    result = refresh_library.refresh(
        library, entries, mirror=mirror, provider=environment_provider, jobs=1, seconds=20
    )
    assert result == ([], [], [d["document"] for d in entries])
    assert time.monotonic() - started < 90 and not library.exists()


def test_official_context_is_added_kept_and_never_fails_a_docket(tmp_path, builder, monkeypatch):
    calls, _ = builder
    summary = {"text": "Fictional abstract.", "url": "https://www.regulations.gov/docket/SYN"}
    lookups = []

    def context(key, document):
        lookups.append(document)
        return {"officialSummary": summary}, document == SECOND

    monkeypatch.setattr(refresh_library, "official_context", context)
    library = package(tmp_path / "featured.zip", asset(FIRST, days=2), asset(SECOND, days=3))
    done, failed, _ = refresh_library.refresh(library, DOCKETS, key="synthetic")
    # A rate limit ends the lookups without failing anything.
    assert (lookups, len(done), failed) == ([THIRD, SECOND], 3, [])
    assert snapshots(library)[SECOND][1]["officialSummary"] == summary
    assert "officialSummary" not in snapshots(library)[FIRST][1]

    # A rebuilt analysis keeps the context found earlier.
    refresh_library.refresh(library, DOCKETS)
    assert snapshots(library)[SECOND][1]["officialSummary"] == summary


def test_lookup_errors_give_no_context(monkeypatch):
    import requests

    def unreachable(*_args, **_kwargs):
        raise requests.ConnectionError

    monkeypatch.setattr(requests.Session, "get", unreachable)
    assert refresh_library.official_context("synthetic", FIRST) == ({}, False)


def test_reconfirming_an_unchanged_docket_renews_its_age_but_not_its_date(tmp_path):
    pytest.importorskip("sklearn")
    from .test_build_library import ENTRY, FakeS3, Provider, docket_files

    library = tmp_path / "featured.zip"
    options = {"mirror": FakeS3(docket_files()), "provider": Provider}
    refresh_library.refresh(library, [ENTRY], **options)
    [(entry, raw)] = load_package(library, **build_library.LIBRARY_LIMITS)
    # An old analysis that an earlier workflow marked as verified.
    dataset = json.loads(raw)
    dataset["dataset"]["snapshot"] = ago(200)[:10]
    dataset["dataset"]["fullAnalysis"]["verified"] = ago(200)[:10]
    raw = json.dumps(dataset).encode()
    entry |= {
        "date": ago(200)[:10],
        "sha256": hashlib.sha256(raw).hexdigest(),
        "verifiedAt": ago(44),
    }
    write_package(library, [(entry, raw)])

    options["mirror"].fetched.clear()
    done, failed, _ = refresh_library.refresh(library, [ENTRY], **options)
    assert (done, failed, options["mirror"].fetched) == ([ENTRY["document"]], [], [])
    [(renewed, unchanged)] = load_package(library, **build_library.LIBRARY_LIMITS)
    assert renewed["verifiedAt"] > ago(1)
    assert (renewed["date"], unchanged) == (entry["date"], raw)


def test_artifacts_come_only_from_completed_master_runs_of_the_workflow(monkeypatch):
    repo = "example/synthetic"
    runs = {
        1: {},
        2: {"event": "pull_request"},
        3: {"workflow_id": 1},
        4: {"head_repository": {"full_name": "fork/synthetic"}},
        5: {"status": "in_progress"},
    }
    artifacts = [
        {
            "id": key,
            "expired": False,
            "size_in_bytes": 10,
            "created_at": str(key),
            "workflow_run": {"id": key, "head_branch": "master"},
        }
        for key in runs
    ]

    def github(path):
        if "/artifacts?" in path:
            return json.dumps({"artifacts": artifacts}).encode()
        if path.endswith("/library.yml"):
            return b'{"id": 99}'
        key = int(path.rsplit("/", 1)[-1])
        run = {
            "id": key,
            "status": "completed",
            "workflow_id": 99,
            "event": "push",
            "head_repository": {"full_name": repo},
            "head_branch": "master",
        }
        return json.dumps(run | runs[key]).encode()

    monkeypatch.setenv("GITHUB_REPOSITORY", repo)
    monkeypatch.setenv("GITHUB_RUN_ID", "100")
    monkeypatch.setattr(discovery_assets, "github", github)
    found = discovery_assets.trusted_artifacts(
        "explorer-library-v1", "library.yml", library_assets.EVENTS, 100
    )
    assert [run for _, run in found] == [1]


def test_the_estimate_grows_with_each_attachment_once():
    docket = DOCKETS[0]
    prefix = build_library.comment_prefix(docket)
    raw, derived = refresh_library.library_attachments.prefixes(prefix)
    files = [
        (f"{prefix}{FIRST}.json", "1", "a", ""),
        (f"{raw}{FIRST}_attachment_1.pdf", "1", "a", ""),
        (f"{raw}{FIRST}_attachment_1.docx", "1", "a", ""),
        (f"{derived}pypdf/{FIRST}_attachment_1_extracted.txt", "1", "a", ""),
    ]
    assert refresh_library.listed_seconds(docket, files) == refresh_library.estimated_seconds(1, 1)
