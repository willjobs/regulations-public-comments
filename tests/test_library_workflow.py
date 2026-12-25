"""Carrying the library between workflow runs, with synthetic packages and no network."""

import hashlib
import io
import json
import shutil
import sys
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
from refresh_discovery import BudgetExceeded  # noqa: E402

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

    def download(url, destination, limit):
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
        calls.append((document, "api" in options))
        if "api" in options:
            options["api"].budget.used += 5
        if document in failing:
            raise ValueError("synthetic docket failure")
        return asset(document, days=0, verified="api" in options), {}

    monkeypatch.setattr(build_library, "build_entry", build_entry)
    return calls, failing


class Client:
    def __init__(self, _key, limit, _seconds):
        from types import SimpleNamespace

        self.budget = SimpleNamespace(limit=limit, used=0, get=None)

    def close(self):
        pass


def test_refresh_saves_each_docket_and_takes_the_longest_waiting_first(tmp_path, builder):
    calls, failing = builder
    library = package(tmp_path / "featured.zip", asset(FIRST, days=2), asset(SECOND, days=9))
    failing.add(SECOND)
    before = load_package(library, **build_library.LIBRARY_LIMITS)
    done, failed, deferred = refresh_library.refresh(library, DOCKETS)
    assert [document for document, _ in calls] == [THIRD, SECOND, FIRST]
    assert (done, failed, deferred) == ([THIRD, FIRST], [SECOND], [])
    after = dict(
        (entry["document"], raw)
        for entry, raw in load_package(library, **build_library.LIBRARY_LIMITS)
    )
    assert after[SECOND] == dict((entry["document"], raw) for entry, raw in before)[SECOND]
    assert set(after) == {FIRST, SECOND, THIRD}
    assert list(tmp_path.iterdir()) == [library]


def test_refresh_respects_budgets_and_never_unverifies(tmp_path, builder, monkeypatch):
    calls, _ = builder
    monkeypatch.setattr(refresh_library, "DiscoveryClient", Client)
    library = package(
        tmp_path / "featured.zip",
        asset(FIRST, days=9, verified=True, total=100_000),
        asset(SECOND, days=8, verified=True),
    )
    # The large docket does not fit the request budget, and the smaller ones still run.
    done, _, deferred = refresh_library.refresh(library, DOCKETS, key="synthetic", requests=100)
    assert (done, deferred) == ([THIRD, SECOND], [FIRST])
    assert calls == [(THIRD, True), (SECOND, True)]

    calls.clear()
    library = package(tmp_path / "featured.zip", asset(FIRST, verified=True), asset(SECOND))
    done, _, deferred = refresh_library.refresh(library, DOCKETS)
    assert deferred == [FIRST]
    assert calls == [(THIRD, False), (SECOND, False)]

    calls.clear()
    moment = iter([0, 100, 100, 100])
    done, _, deferred = refresh_library.refresh(
        library, DOCKETS, seconds=50, clock=lambda: next(moment)
    )
    assert not calls and not done and len(deferred) == 3


def test_requests_are_spread_to_stay_within_the_hourly_limit():
    from types import SimpleNamespace

    now, waits = [0.0], []

    def sleep(seconds):
        waits.append(seconds)
        now[0] += seconds

    session = SimpleNamespace(get=lambda url: url, collection_deadline=5000)
    refresh_library.Pace(2, clock=lambda: now[0], sleep=sleep).wrap(session)
    assert [session.get("a"), session.get("b"), session.get("c")] == ["a", "b", "c"]
    assert waits == [3600]
    session.get("d")
    with pytest.raises(BudgetExceeded):
        session.get("e")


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
