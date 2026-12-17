import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from regulations_public_comments import CommentsDownloader, DownloadSummary, cli


def detail(item_id, **attributes):
    return {"data": {"id": item_id, "attributes": attributes}}


def listing(*responses):
    return {
        "data": [response["data"] for response in responses],
        "meta": {"totalElements": len(responses), "lastPage": True},
    }


class ExportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)
        self.client = CommentsDownloader("DEMO_KEY")

    def test_csv_sparse_batches_keep_columns_and_multiline_values(self):
        output = self.path / "comments.csv"
        responses = [
            detail("A", comment="line 1\nline 2"),
            detail("B", organization=None, comment="B", novel={"value": 1}),
            detail("C", organization="Agency", comment="C"),
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses):
            self.client.gather_details(
                "comments", ["A", "B", "C"], csv_filename=output, insert_every_n_rows=1
            )
        with output.open(newline="") as file:
            rows = list(csv.DictReader(file))
        self.assertEqual([row["commentId"] for row in rows], list("ABC"))
        self.assertEqual(rows[0]["comment"], "line 1\nline 2")
        self.assertEqual(rows[1]["comment"], "B")
        self.assertEqual(rows[2]["organization"], "Agency")
        self.assertNotIn("organization", json.loads(rows[0]["rawAttributes"]))
        self.assertIsNone(json.loads(rows[1]["rawAttributes"])["organization"])
        self.assertEqual(json.loads(rows[1]["rawAttributes"])["novel"], {"value": 1})

    def test_legacy_csv_is_extended_and_header_refresh_keeps_new_rows(self):
        output = self.path / "documents.csv"
        output.write_text("title,documentId,custom\nold,A,first\nold B,B,legacy\n", encoding="utf8")
        with patch.object(
            self.client,
            "get_request_json",
            return_value=listing(detail("A", title="updated", agencyId="FDA", openForComment=True)),
        ):
            self.client.gather_headers("documents", {}, csv_filename=output)
        with output.open(newline="") as file:
            rows = {row["documentId"]: row for row in csv.DictReader(file)}
        self.assertEqual(rows["A"]["title"], "updated")
        self.assertEqual(rows["A"]["agencyId"], "FDA")
        self.assertEqual(rows["B"]["custom"], "legacy")

    def test_existing_sqlite_is_migrated_and_refresh_upserts_sparse_optional_fields(self):
        db = self.path / "legacy.db"
        with closing(sqlite3.connect(db)) as conn, conn:
            conn.executescript("""
                CREATE TABLE documents_header (
                    documentId TEXT NOT NULL UNIQUE, title TEXT, objectId TEXT,
                    sqltime TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                INSERT INTO documents_header (documentId, title, objectId) VALUES ('A', 'old', 'internal');
            """)
        responses = [
            listing(
                detail("A", title="updated", agencyId="FDA", openForComment=True, novel=[1, 2])
            ),
            listing(detail("B", title="sparse")),
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses):
            self.client.gather_headers("documents", {}, db_filename=db)
            self.client.gather_headers("documents", {}, db_filename=db)
        with closing(sqlite3.connect(db)) as conn, conn:
            rows = conn.execute(
                "SELECT documentId, title, agencyId, openForComment, rawAttributes FROM documents_header ORDER BY documentId"
            ).fetchall()
            self.assertFalse(
                conn.execute("SELECT name FROM sqlite_master WHERE name='tmp'").fetchone()
            )
        self.assertEqual(
            [row[:4] for row in rows], [("A", "updated", "FDA", 1), ("B", "sparse", None, None)]
        )
        self.assertEqual(json.loads(rows[0][4])["novel"], [1, 2])

    def test_database_workflow_persists_parent_context_and_attachment_metadata(self):
        db = self.path / "output.db"
        stamp = "2021-01-01T05:00:00Z"
        responses = [
            listing(detail("D-1", objectId="parent", lastModifiedDate=stamp)),
            listing(detail("C-1", lastModifiedDate=stamp)),
            {
                **detail("C-1", modifyDate=stamp, comment="one"),
                "included": [
                    {
                        "type": "attachments",
                        "id": "first",
                        "attributes": {"fileFormats": [{"fileUrl": "https://example.org/a"}]},
                    }
                ],
            },
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses):
            self.client.gather_comments_by_docket("D", db_filename=db)
        with closing(sqlite3.connect(db)) as conn, conn:
            self.assertEqual(
                conn.execute(
                    "SELECT docketId, commentOnDocumentId, commentOn FROM comments_header"
                ).fetchone(),
                ("D", "D-1", "parent"),
            )
            link, attachments = conn.execute(
                "SELECT attachmentLinks, attachments FROM comments_detail"
            ).fetchone()
            self.assertEqual(link, "https://example.org/a")
            self.assertEqual(json.loads(attachments)[0]["id"], "first")

    def test_big_raw_attributes_are_read_and_rewritten_without_global_csv_change(self):
        output = self.path / "comments.csv"
        large = "a" * 70000
        responses = [
            listing(detail("C", title="initial", firstNote=large, secondNote=large)),
            listing(detail("C", title="refresh", firstNote=large, secondNote=large)),
        ]
        previous_limit = csv.field_size_limit()
        with patch.object(self.client, "get_request_json", side_effect=responses):
            self.client.gather_headers("comments", {}, csv_filename=output)
            self.assertEqual(self.client.get_ids_from_csv(output, "comments"), ["C"])
            self.client.gather_headers("comments", {}, csv_filename=output)
        self.assertEqual(self.client.get_ids_from_csv(output, "comments"), ["C"])
        self.assertEqual(csv.field_size_limit(), previous_limit)
        self.assertIn("refresh", output.read_text())

    def test_sparse_refresh_preserves_parent_relationships_and_updates_present_values(self):
        db = self.path / "comments.db"
        output = self.path / "comments.csv"
        responses = [
            listing(
                detail(
                    "C", title="old", docketId="D", commentOn="internal", commentOnDocumentId="D-1"
                )
            ),
            listing(detail("C", title="middle")),
            listing(
                detail("C", title="new", commentOn="other", docketId=None, commentOnDocumentId="")
            ),
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses):
            for _ in range(len(responses)):
                self.client.gather_headers("comments", {}, db_filename=db, csv_filename=output)
        with closing(sqlite3.connect(db)) as conn, conn:
            row = conn.execute(
                "SELECT title, docketId, commentOn, commentOnDocumentId, rawAttributes FROM comments_header"
            ).fetchone()
        self.assertEqual(row[:4], ("new", "D", "other", "D-1"))
        self.assertEqual(
            json.loads(row[4]),
            {"title": "new", "commentOn": "other", "docketId": None, "commentOnDocumentId": ""},
        )
        with output.open(newline="") as file:
            row = next(csv.DictReader(file))
        self.assertEqual(
            tuple(row[key] for key in ("title", "docketId", "commentOn", "commentOnDocumentId")),
            ("new", "D", "other", "D-1"),
        )
        self.assertIsNone(json.loads(row["rawAttributes"])["docketId"])

    def test_cli_flags_partial_details_with_nonzero_exit_code(self):
        with patch("regulations_public_comments.cli.CommentsDownloader") as downloader:
            downloader.return_value.gather_comments_by_document.return_value = DownloadSummary(
                ("A",), ("B",), ()
            )
            self.assertEqual(cli.main(["--key", "demo", "--document", "D"]), 1)
            downloader.return_value.close.assert_called_once()

    def test_csv_id_reader_preserves_order_and_optionally_deduplicates(self):
        output = self.path / "comments.csv"
        output.write_text(
            'title,commentId\n"line one\nline two",B\nother,A\nrepeat,B\n', encoding="utf8"
        )
        self.assertEqual(self.client.get_ids_from_csv(output, "comment"), ["B", "A", "B"])
        self.assertEqual(self.client.get_ids_from_csv(output, "comments", unique=True), ["B", "A"])
        output.write_text("", encoding="utf8")
        self.assertEqual(self.client.get_ids_from_csv(output, "comments"), [])

    def test_csv_id_reader_rejects_missing_column_and_malformed_rows(self):
        output = self.path / "comments.csv"
        for original, message in (
            ("title\nhello\n", "Missing id column commentId"),
            ("commentId,title\nA\n", "Malformed CSV row"),
            ("commentId,title\nA,hello,extra\n", "Malformed CSV row"),
        ):
            with self.subTest(original=original):
                output.write_text(original, encoding="utf8")
                with self.assertRaisesRegex(ValueError, message):
                    self.client.get_ids_from_csv(output, "comments")

    def test_legacy_csv_without_final_newline_can_be_extended(self):
        output = self.path / "comments.csv"
        output.write_text("commentId,comment\nA,old", encoding="utf8")
        with patch.object(self.client, "get_request_json", return_value=detail("B", comment="new")):
            self.client.gather_details("comments", ["B"], csv_filename=output)
        with output.open(newline="", encoding="utf8") as source:
            self.assertEqual(
                [(row["commentId"], row["comment"]) for row in csv.DictReader(source)],
                [("A", "old"), ("B", "new")],
            )

    def test_failed_csv_rewrite_keeps_original_and_cleans_up_temporary_file(self):
        output = self.path / "comments.csv"
        original = b"commentId,comment\nA\n"
        output.write_bytes(original)
        with patch.object(self.client, "get_request_json", return_value=detail("B", comment="new")):
            with self.assertRaisesRegex(ValueError, "Malformed CSV row"):
                self.client.gather_details("comments", ["B"], csv_filename=output)
        self.assertEqual(output.read_bytes(), original)
        self.assertEqual(list(self.path.iterdir()), [output])
