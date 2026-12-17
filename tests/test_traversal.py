import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from regulations_public_comments import CommentsDownloader


def page(*resources):
    return {"data": list(resources), "meta": {"totalElements": len(resources), "lastPage": True}}


def item(item_id, **attributes):
    return {"id": item_id, "attributes": attributes}


class TraversalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "details.csv"
        self.client = CommentsDownloader("DEMO_KEY")

    def rows(self):
        with self.path.open(newline="") as file:
            return list(csv.DictReader(file))

    def test_docket_passes_object_ids_uses_fallback_and_preserves_relationships(self):
        responses = [
            page(item("D-1", objectId="internal-1"), item("D-2")),
            {"data": item("D-2", objectId="internal-2")},
            page(item("C-1")),
            {"data": item("C-1", comment="One")},
            page(item("C-2")),
            {"data": item("C-2", comment="Two")},
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses) as request:
            summary = self.client.gather_comments_by_docket("D", csv_filename=str(self.path))
        self.assertEqual(summary.collected_ids, ("C-1", "C-2"))
        calls = request.call_args_list
        self.assertEqual(
            [c.args[0].split("/v4/")[-1] for c in calls],
            ["documents", "documents/D-2", "comments", "comments/C-1", "comments", "comments/C-2"],
        )
        self.assertEqual(calls[0].kwargs["params"]["filter[docketId]"], "D")
        self.assertEqual(calls[2].kwargs["params"]["filter[commentOnId]"], "internal-1")
        self.assertEqual(calls[4].kwargs["params"]["filter[commentOnId]"], "internal-2")
        rows = self.rows()
        self.assertEqual([r["commentOnDocumentId"] for r in rows], ["D-1", "D-2"])
        self.assertEqual([r["docketId"] for r in rows], ["D", "D"])
        self.assertEqual([r["commentOn"] for r in rows], ["internal-1", "internal-2"])

    def test_docket_finishes_listing_documents_before_requesting_comments(self):
        first = page(item("D-1", objectId="internal-1"))
        first["meta"].update(totalElements=2, lastPage=False, pageNumber=1)
        second = page(item("D-2", objectId="internal-2"))
        second["meta"].update(totalElements=2, pageNumber=2)

        def server(endpoint, params, **kwargs):
            resource = endpoint.split("/v4/")[-1]
            if resource == "documents":
                return first if params["page[number]"] == 1 else second
            return page()

        with patch.object(self.client, "get_request_json", side_effect=server) as request:
            summary = self.client.gather_comments_by_docket("D", csv_filename=self.path)
        self.assertTrue(summary.complete)
        self.assertEqual(
            [c.args[0].split("/v4/")[-1] for c in request.call_args_list],
            ["documents", "documents", "comments", "comments"],
        )

    def test_document_entrypoint_uses_document_detail_and_parent_filter(self):
        responses = [
            {"data": item("D-1", objectId="internal", docketId="D")},
            page(item("C-1")),
            {"data": item("C-1", commentOnDocumentId=None, comment="One")},
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses) as request:
            self.client.gather_comments_by_document("D-1", csv_filename=str(self.path))
        self.assertEqual(
            request.call_args_list[1].kwargs["params"]["filter[commentOnId]"], "internal"
        )
        self.assertEqual(self.rows()[0]["commentOnDocumentId"], "D-1")
        self.assertEqual(self.rows()[0]["docketId"], "D")

    def test_all_document_attachments_and_file_formats_are_exported(self):
        attachments = [
            {
                "type": "attachments",
                **item(
                    "first",
                    title="First",
                    fileFormats=[
                        {"fileUrl": "https://example.org/first.pdf", "format": "pdf", "size": 1},
                        {"fileUrl": "https://example.org/first.txt", "format": "txt", "size": 2},
                    ],
                ),
            },
            {
                "type": "attachments",
                **item(
                    "second",
                    fileFormats=[{"fileUrl": "https://example.org/second.pdf", "format": "pdf"}],
                ),
            },
            {"type": "attachments", **item("restricted", fileFormats=None)},
            {"type": "documents", **item("unrelated")},
        ]
        responses = [
            {"data": item("D-1"), "included": attachments},
            {"data": item("D-2"), "included": []},
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses) as request:
            self.client.gather_details("documents", ["D-1", "D-2"], csv_filename=str(self.path))
        self.assertTrue(
            all(c.kwargs["params"] == {"include": "attachments"} for c in request.call_args_list)
        )
        first, second = self.rows()
        self.assertEqual(
            first["attachmentLinks"].split("|"),
            [
                "https://example.org/first.pdf",
                "https://example.org/first.txt",
                "https://example.org/second.pdf",
            ],
        )
        metadata = json.loads(first["attachments"])
        self.assertEqual([a["id"] for a in metadata], ["first", "second", "restricted"])
        self.assertEqual(metadata[0]["attributes"]["fileFormats"][1]["size"], 2)
        self.assertEqual(json.loads(second["attachments"]), [])

    def test_empty_docket_preserves_error(self):
        with patch.object(self.client, "get_request_json", return_value=page()):
            with self.assertRaisesRegex(ValueError, "has no documents"):
                self.client.gather_comments_by_docket("D", csv_filename=str(self.path))

    def test_docket_deduplicates_comments_shared_by_multiple_documents(self):
        responses = [
            page(item("D-1", objectId="internal-1"), item("D-2", objectId="internal-2")),
            page(item("C-1")),
            {"data": item("C-1", comment="Shared")},
            page(item("C-1"), item("C-2")),
            {"data": item("C-2", comment="Second document")},
        ]
        with patch.object(self.client, "get_request_json", side_effect=responses) as request:
            summary = self.client.gather_comments_by_docket("D", csv_filename=self.path)
        self.assertTrue(summary.complete)
        self.assertEqual(summary.collected_ids, ("C-1", "C-2"))
        self.assertEqual(
            [call.args[0].split("/v4/")[-1] for call in request.call_args_list],
            ["documents", "comments", "comments/C-1", "comments", "comments/C-2"],
        )
        self.assertEqual(
            [(row["commentId"], row["commentOnDocumentId"]) for row in self.rows()],
            [("C-1", "D-1"), ("C-2", "D-2")],
        )

    def test_document_without_object_id_fails_before_searching_comments(self):
        with patch.object(
            self.client, "get_request_json", return_value={"data": item("D-1")}
        ) as request:
            with self.assertRaisesRegex(RuntimeError, "document D-1 lacks an internal objectId"):
                self.client.gather_comments_by_document("D-1", csv_filename=self.path)
        request.assert_called_once()
        self.assertFalse(self.path.exists())
