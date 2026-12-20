"""Run the copyable download, search, and resume examples without network access."""

import csv
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch
from urllib.parse import parse_qsl, urlsplit

import requests

ROOT = Path(__file__).resolve().parents[1]


def snippet(page, heading):
    section = (ROOT / "docs" / page).read_text(encoding="utf-8").split(f"## {heading}\n")[1]
    return re.search(r"```python\n(.*?)\n```", section, re.DOTALL)[1]


def request_key(url):
    parsed = urlsplit(url)
    return parsed.netloc, parsed.path, frozenset(parse_qsl(parsed.query))


def recorded_responses(name):
    path = ROOT / "tests" / "cassettes" / f"{name}.vcr.json"
    return {
        request_key(exchange["request"]["uri"]): exchange["response"]["body"]["string"]
        for exchange in json.loads(path.read_text(encoding="utf-8"))["interactions"]
    }


class TestDocExamples(TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(TemporaryDirectory()))
        previous_dir = Path.cwd()
        os.chdir(self.directory)
        self.addCleanup(os.chdir, previous_dir)
        self.enterContext(patch.dict(os.environ, {"REGULATIONS_GOV_API_KEY": "offline-example"}))

    def replay(self, records):
        def send(request, **kwargs):
            response = requests.Response()
            response.status_code = 200
            response.url = request.url
            response.request = request
            response._content = records[request_key(request.url)].encode("utf-8")
            response.encoding = "utf-8"
            return response

        return patch.object(requests.Session, "send", side_effect=send)

    def test_document_sqlite_example(self):
        code = snippet("examples.md", "How do I download comments for a document?")
        with self.replay(recorded_responses("document-comments")):
            exec(code.replace("FDA-2009-N-0501-0012", "fixture-documents-1"), {})
        with closing(sqlite3.connect("comments.db")) as conn:
            rows = conn.execute("SELECT commentId, comment FROM comments_detail").fetchall()
        self.assertEqual(len(rows), 4)
        self.assertTrue(all(comment.startswith("Synthetic") for _, comment in rows))

    def test_filtered_count_and_details_examples(self):
        records = recorded_responses("document-comments")
        host = "api.regulations.gov"
        path = "/v4/comments"
        filters = {
            ("filter[agencyId]", "EPA"),
            ("filter[postedDate][ge]", "2021-01-01"),
            ("filter[postedDate][le]", "2021-01-07"),
        }
        listing = next(
            body
            for (record_host, record_path, query), body in records.items()
            if record_host == host and record_path == path and ("page[number]", "1") in query
        )
        # Reuse recorded comment rows for the documented EPA filters.
        records[host, path, frozenset(filters | {("page[size]", "250")})] = listing
        page = {
            ("page[size]", "250"),
            ("page[number]", "1"),
            ("sort", "lastModifiedDate,documentId"),
        }
        records[host, path, frozenset(filters | page)] = listing
        env = {}
        with self.replay(records), patch("builtins.print") as report:
            exec(snippet("examples.md", "How many comments match a query?"), env)
            report.assert_called_once_with(4)
            exec(snippet("examples.md", "How do I get the full text for those matches?"), env)
        self.assertTrue(env["summary"].complete)
        with Path("epa-details.csv").open(encoding="utf-8", newline="") as source:
            self.assertEqual(len(list(csv.DictReader(source))), 4)

    def test_docket_resume_example(self):
        code = snippet("large-downloads.md", "How do I pick up a SQLite download that stopped?")
        code = code.replace("FDA-2021-N-0270", "fixture-dockets-1")
        records = recorded_responses("docket-comments")
        with self.replay(records):
            exec(code.replace(", resume=True", ""), {})
        discovery_only = {key: body for key, body in records.items() if "/comments/" not in key[1]}
        env = {}
        with self.replay(discovery_only):
            exec(code, env)
        self.assertTrue(env["summary"].complete)
        self.assertEqual(len(env["summary"].resumed_ids), 8)
        self.assertEqual(env["summary"].collected_ids, ())
