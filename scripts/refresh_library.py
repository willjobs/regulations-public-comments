"""Refresh the library one docket at a time, saving after each.

An unchanged docket is reused and a new or changed one is built from the Mirrulations archive,
several at once in separate processes. New dockets go first, then those confirmed longest ago,
and the largest first among those of the same day. A docket that may not finish within the time
limit is left for the next run. With an API key, a few requests add the official summary and comment status
to each docket. A failed lookup never fails a docket.
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from functools import partial
from multiprocessing import get_context
from multiprocessing.connection import wait
from pathlib import Path

import build_library
import library_attachments
from automatic_featured import (
    encode,
    load_package,
    valid_official_status,
    write_package,
)
from build_library import DOCKETS, LIBRARY_LIMITS, Mirror, load_dockets
from discovery_assets import MAX_SNAPSHOT
from prepare_explorer_snapshot import ROOT
from refresh_discovery import DiscoveryClient, official_status

from regulations_public_comments._official_summary import official_summary
from regulations_public_comments.analytics import MiniLMProvider

CONTEXT = ("officialSummary", "officialStatus")
# The docket, the document, its status and any later rule, with room for one retry.
CONTEXT_REQUESTS = 6
CONTEXT_SECONDS = 60
# The most memory that building one docket is expected to need.
WORKER_MEMORY = 3 * 1024**3
# Early in a run even the largest docket is started, so none is put off forever.
START_WINDOW = 0.1
LISTING_THREADS = 8
# One model thread is set on the provider. These limit the numeric libraries to one as well.
SINGLE_THREAD = {
    "OMP_NUM_THREADS": "1",
    "OPENBLAS_NUM_THREADS": "1",
    "MKL_NUM_THREADS": "1",
    "TOKENIZERS_PARALLELISM": "false",
    "PYTHONUNBUFFERED": "1",
}
SECRET = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD)$", re.IGNORECASE)


def published(package):
    return {
        entry["document"]: (entry, raw) for entry, raw in load_package(package, **LIBRARY_LIMITS)
    }


def build_order(dockets, assets, sizes):
    """New dockets first, then those confirmed longest ago, the largest first within a day."""

    def priority(docket):
        document = docket["document"]
        day = assets[document][0]["verifiedAt"][:10] if document in assets else ""
        return day, -sizes.get(document, 0)

    return sorted(dockets, key=priority)


def estimated_seconds(comments, attachments=0):
    """A generous guess at building a docket on one thread.

    Embedding grows with the number of comments and the length of their attachments, and
    clustering with the square of the number of comments.
    """
    return 60 + 0.1 * comments + 4e-7 * comments**2 + 0.5 * attachments


def listed_seconds(docket, files):
    """The estimate for a docket from its listing of comments, attachments and archive text."""
    prefix = build_library.comment_prefix(docket)
    raw = library_attachments.prefixes(prefix)[0]
    comments = sum(item[0].startswith(prefix) for item in files)
    # Several formats of one attachment are read once.
    attachments = {item[0].rsplit(".", 1)[0] for item in files if item[0].startswith(raw)}
    return estimated_seconds(comments, len(attachments))


def available_memory():
    try:
        with open("/proc/meminfo", encoding="ascii") as lines:
            for line in lines:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    return None


def worker_count(cpus=None, memory=None):
    """One process for each CPU, or fewer when memory is short."""
    if cpus is None:
        usable = getattr(os, "sched_getaffinity", None)
        cpus = len(usable(0)) if usable else os.cpu_count() or 1
    memory = available_memory() if memory is None else memory
    return cpus if memory is None else max(1, min(cpus, memory // WORKER_MEMORY))


def list_dockets(mirror, dockets):
    """List each docket's files. One that cannot be listed now is retried when it is built."""

    def listing(docket):
        try:
            return build_library.list_inputs(mirror, docket)
        except Exception as error:
            print(f"Could not list {docket['document']} ({type(error).__name__}).")
            return None

    with ThreadPoolExecutor(LISTING_THREADS) as pool:
        found = pool.map(listing, dockets)
        return {d["document"]: files for d, files in zip(dockets, found, strict=True) if files}


@contextmanager
def worker_environment():
    """Start processes without credentials and with single-threaded numeric libraries."""
    saved = dict(os.environ)
    try:
        for name in [name for name in os.environ if SECRET.search(name)]:
            del os.environ[name]
        os.environ.update(SINGLE_THREAD)
        yield
    finally:
        os.environ.clear()
        os.environ.update(saved)


def build_in_worker(connection, entry, previous, options):
    """Build one docket and send the asset, or the reason it failed, to the parent."""
    try:
        asset, timings = build_library.build_entry(entry, previous, **options)
        connection.send((asset, timings, None))
    except Exception as error:
        connection.send((None, None, f"{type(error).__name__}: {error}"))


def start_worker(entry, previous, options):
    context = get_context("spawn")
    receiver, sender = context.Pipe(duplex=False)
    process = context.Process(
        target=build_in_worker, args=(sender, entry, previous, options), daemon=True
    )
    with worker_environment():
        process.start()
    # Only the worker holds the sending end, so its death is seen as the end of the pipe.
    sender.close()
    return receiver, process


def worker_result(receiver, process):
    try:
        result = receiver.recv()
    except (EOFError, OSError):
        result = None
    receiver.close()
    process.join()
    return result or (None, None, f"The worker stopped with exit code {process.exitcode}")


def official_context(key, document):
    """Look up what can be read about a document, and whether the API is rate limiting."""
    docket = document.rsplit("-", 1)[0]
    found = {}
    with DiscoveryClient(key, CONTEXT_REQUESTS, CONTEXT_SECONDS) as api:
        try:
            if summary := official_summary(api.get_request_json, docket, document):
                found["officialSummary"] = summary
            status = official_status(api.get_request_json, docket, document)
            if status and valid_official_status(status, document):
                found["officialStatus"] = status
        except Exception as error:  # Optional context never fails a docket.
            print(f"Official context unavailable for {document} ({type(error).__name__}).")
        return found, api.budget.rate_limited


def add_context(package, document, previous, found):
    """Put the official context on a saved entry, keeping earlier values that were not found."""
    assets = load_package(package, **LIBRARY_LIMITS)
    earlier = json.loads(previous[1])["dataset"] if previous else {}
    context = {name: earlier[name] for name in CONTEXT if name in earlier} | found
    for index, (entry, raw) in enumerate(assets):
        if entry["document"] != document:
            continue
        snapshot = json.loads(raw)
        if all(snapshot["dataset"].get(name) == value for name, value in context.items()):
            return
        snapshot["dataset"].update(context)
        updated = encode(snapshot)
        if len(updated) > MAX_SNAPSHOT:
            return
        assets[index] = {**entry, "sha256": hashlib.sha256(updated).hexdigest()}, updated
        temporary = package.with_name(f"next-{package.name}")
        write_package(temporary, assets)
        temporary.replace(package)


def save(package, dockets, document, asset):
    """Put one asset in the package, leaving the others as they are."""
    assets = published(package) | {document: asset}
    temporary = package.with_name(f"next-{package.name}")
    try:
        build_library.save_package(
            temporary, [assets[d["document"]] for d in dockets if d["document"] in assets]
        )
        if temporary.is_file():
            temporary.replace(package)
    finally:
        temporary.unlink(missing_ok=True)


def refresh(
    package,
    dockets,
    *,
    key=None,
    mirror=None,
    provider=None,
    jobs=0,
    seconds=None,
    clock=time.monotonic,
    **options,
):
    """Return the documents that were refreshed, those that failed and those deferred.

    With `jobs` processes, the mirror and provider factory must be picklable. With none, the
    dockets are built one at a time in this process. Only this process writes the package.
    """
    started = clock()
    done, failed, deferred = [], [], []
    assets = published(package)
    listings = list_dockets(mirror, dockets) if mirror else {}
    # The expected seconds for each docket, which also ranks dockets by size.
    sizes = {
        document: estimated_seconds(entry.get("sourceTotal", 0))
        for document, (entry, _) in assets.items()
    } | {
        docket["document"]: listed_seconds(docket, listings[docket["document"]])
        for docket in dockets
        if docket["document"] in listings
    }
    queue = build_order(dockets, assets, sizes)
    running = {}
    options |= {"mirror": mirror, "provider": provider}

    def fail(document, reason):
        print(f"Failed {document}: {reason}", flush=True)
        failed.append(document)

    def finish(document, asset, timings, error):
        nonlocal key
        if error:
            fail(document, error)
            return
        previous = published(package).get(document)
        try:
            save(package, dockets, document, asset)
        except (OSError, ValueError) as problem:
            fail(document, f"{type(problem).__name__}: {problem}")
            return
        if document not in published(package):
            fail(document, "Left out of the package")
            return
        done.append(document)
        spent = ", ".join(f"{n} {v:.1f} s" for n, v in timings.items() if n != "reused")
        print(f"{document}: {'reused' if timings.get('reused') else 'saved'} {spent}", flush=True)
        found = {}
        if key:
            found, limited = official_context(key, document)
            if limited:
                print("::warning::The API is rate limiting, so later lookups are skipped.")
                key = None
        add_context(package, document, previous, found)

    while queue or running:
        while queue and len(running) < max(jobs, 1):
            docket = queue.pop(0)
            document = docket["document"]
            previous = published(package).get(document)
            listing = listings.get(document)
            if (
                listing
                and previous
                and previous[0].get("inputFingerprint")
                == build_library.input_fingerprint(docket, listing)
            ):
                finish(document, build_library.reused(previous), {"reused": True}, None)
                continue
            elapsed = clock() - started
            if (
                seconds is not None
                and elapsed >= START_WINDOW * seconds
                and elapsed + sizes.get(document, estimated_seconds(0)) > seconds
            ):
                deferred.append(document)
                continue
            extra = {"listing": listing} if listing else {}
            if jobs:
                receiver, process = start_worker(docket, previous, options | extra)
                running[receiver] = document, process
                continue
            try:
                asset, timings = build_library.build_entry(docket, previous, **options, **extra)
            except Exception as error:
                finish(document, None, None, f"{type(error).__name__}: {error}")
            else:
                finish(document, asset, timings, None)
        if not running:
            continue
        left = None if seconds is None else max(0, started + seconds - clock())
        ready = wait(list(running), left)
        for receiver in ready:
            document, process = running.pop(receiver)
            finish(document, *worker_result(receiver, process))
        if not ready and seconds is not None and clock() - started >= seconds:
            # Out of time. What is saved stays, and the rest waits for the next run.
            for receiver, (document, process) in running.items():
                process.kill()
                process.join()
                receiver.close()
                deferred.append(document)
            running.clear()
            deferred.extend(docket["document"] for docket in queue)
            queue.clear()
    return done, failed, deferred


def report(done, failed, deferred=()):
    lines = [f"Refreshed {len(done)} dockets, {len(failed)} failed, {len(deferred)} deferred."]
    if failed:
        lines.append("Failed, keeping any earlier analysis: " + ", ".join(failed))
    if deferred:
        lines.append(
            "Deferred to stay within the time limit: " + ", ".join(deferred) + ". This run did "
            "not build them. The next run takes them up: it starts on Saturday, or dispatch "
            "Explorer library now, leaving 'Ignore the stored library' off."
        )
    if failed or deferred:
        print(f"::warning::{' '.join(lines)}")
    print("\n".join(lines))
    if summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(summary, "a", encoding="utf-8") as output:
            output.write("\n\n".join(lines) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Package to update in place")
    parser.add_argument("--dockets", type=Path, default=DOCKETS)
    parser.add_argument("--model-dir", required=True, type=Path)
    parser.add_argument("--jobs", type=int, help="Processes to use, by default one for each CPU")
    parser.add_argument("--minutes", type=float, default=300, help="Time limit for the refresh")
    args = parser.parse_args()
    package = args.package.resolve()
    if package.is_relative_to(ROOT) and not package.is_relative_to(ROOT / "build"):
        parser.error("Write outside the checkout or under its ignored build directory")
    if tools := library_attachments.missing_tools():
        parser.error(f"Install the tools that read attachments: {', '.join(tools)}")
    jobs = worker_count() if args.jobs is None else args.jobs
    if jobs < 1:
        parser.error("Use at least one process")
    package.parent.mkdir(parents=True, exist_ok=True)
    print(f"Building with {jobs} processes.", flush=True)
    try:
        done, failed, deferred = refresh(
            package,
            load_dockets(args.dockets),
            key=os.environ.get("REGULATIONS_GOV_API_KEY"),
            mirror=Mirror(),
            provider=partial(MiniLMProvider, args.model_dir, threads=1),
            jobs=jobs,
            seconds=args.minutes * 60,
        )
    except (OSError, ValueError, KeyError) as error:
        # An unreadable package is left alone rather than rebuilt over.
        parser.error(f"{type(error).__name__}: {error}")
    report(done, failed, deferred)
    if failed and not done:
        sys.exit(1)


if __name__ == "__main__":
    main()
