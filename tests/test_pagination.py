import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from regulations_public_comments import CommentsDownloader


def resource(item_id, timestamp="2021-04-20T19:46:27Z"):
    return {"id": item_id, "attributes": {"lastModifiedDate": timestamp}}


def page(rows, total, last=True):
    return {"data": rows, "meta": {"totalElements": total, "lastPage": last}}


class PaginationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "headers.csv"
        self.client = CommentsDownloader("DEMO_KEY")

    def download(self, responses, params=None, max_items=None, data_type="comments"):
        with patch.object(self.client, "get_request_json", side_effect=responses) as request:
            self.client.gather_headers(
                data_type, params or {}, csv_filename=str(self.path), max_items=max_items
            )
        return [call.kwargs["params"] for call in request.call_args_list]

    def ids(self, key="commentId"):
        with self.path.open(newline="") as source:
            return [row[key] for row in csv.DictReader(source)]

    def test_overlapping_windows_use_unique_count_and_preserve_bounds(self):
        a, b, c, d, e = [resource(item) for item in "ABCDE"]
        for row, stamp in ((a, "25"), (b, "26"), (e, "28")):
            row["attributes"]["lastModifiedDate"] = f"2021-04-20T19:46:{stamp}Z"
        bounds = {
            "filter[lastModifiedDate][ge]": "2021-04-20 15:46:25",
            "filter[lastModifiedDate][le]": "2021-04-20 15:46:28",
            "filter[postedDate][ge]": "2021-04-20",
        }
        requests = self.download(
            [page([a, b], 5, False), page([c, d], 5), page([c, d], 3, False), page([e], 3)],
            bounds,
        )
        self.assertEqual(self.ids(), list("ABCDE"))
        self.assertEqual(
            requests[0]["filter[lastModifiedDate][ge]"], bounds["filter[lastModifiedDate][ge]"]
        )
        self.assertEqual(requests[2]["filter[lastModifiedDate][ge]"], "2021-04-20 15:46:27")
        self.assertTrue(
            all(
                r["filter[lastModifiedDate][le]"] == bounds["filter[lastModifiedDate][le]"]
                for r in requests
            )
        )
        self.assertTrue(all(r["sort"] == "lastModifiedDate,documentId" for r in requests))

    def test_max_items_is_exact_and_dockets_use_docket_id_tie_break(self):
        a, b, c = [resource(item) for item in "ABC"]
        requests = self.download([page([a, b, c], 3)], max_items=2, data_type="dockets")
        self.assertEqual(self.ids("docketId"), ["A", "B"])
        self.assertEqual(requests[0]["sort"], "lastModifiedDate,docketId")
        self.assertNotIn("filter[lastModifiedDate][ge]", requests[0])

    def test_empty_result_finishes_without_writing(self):
        self.download([page([], 0)])
        self.assertFalse(self.path.exists())

    def test_empty_page_with_advertised_matches_is_incomplete(self):
        with self.assertRaisesRegex(RuntimeError, "Incomplete.*empty"):
            self.download([page([], 2), page([], 2)])

    def test_saturated_timestamp_fails_instead_of_looping(self):
        a, b = [resource(item, "2021-01-10T10:00:00Z") for item in "AB"]
        with patch.object(
            self.client, "get_request_json", side_effect=[page([a, b], 4), page([a, b], 4)]
        ) as request:
            with self.assertRaisesRegex(RuntimeError, "Incomplete.*advance"):
                self.client.gather_headers("comments", {}, csv_filename=str(self.path))
        self.assertEqual(
            request.call_args.kwargs["params"]["filter[lastModifiedDate][ge]"],
            "2021-01-10 05:00:00",
        )

    def test_ambiguous_fall_back_cursor_reports_incomplete(self):
        for stamp in ("2021-11-07T05:30:00Z", "2021-11-07T06:30:00Z"):
            with self.subTest(stamp=stamp):
                with self.assertRaisesRegex(RuntimeError, "Incomplete.*ambiguous"):
                    self.download([page([resource("A", stamp)], 2)])

    def test_unmodified_exact_filter_cannot_be_combined_with_cursor(self):
        with self.assertRaisesRegex(RuntimeError, "Incomplete.*exact"):
            self.download(
                [page([resource("A")], 2)], {"filter[lastModifiedDate]": "2021-04-20 15:46:27"}
            )

    def test_count_uses_search_filters_and_total_instead_of_page_length(self):
        query = {"filter[docketId]": "D"}
        with patch.object(
            self.client, "get_request_json", return_value=page([resource("A")], 470, False)
        ) as request:
            count = self.client.get_items_count("document", query)
        self.assertEqual(count, 470)
        request.assert_called_once_with("https://api.regulations.gov/v4/documents", params=query)

    def test_zero_max_items_skips_requests_and_leaves_existing_export(self):
        self.path.write_text("commentId\nexisting\n", encoding="utf8")
        with patch.object(self.client, "get_request_json") as request:
            self.client.gather_headers("comments", {}, csv_filename=self.path, max_items=0)
        request.assert_not_called()
        self.assertEqual(self.ids(), ["existing"])

    def test_rejects_non_initial_page_before_requesting(self):
        with patch.object(self.client, "get_request_json") as request:
            with self.assertRaisesRegex(ValueError, "must start on page 1"):
                self.client.gather_headers("comments", {"page[number]": 2}, csv_filename=self.path)
        request.assert_not_called()
        self.assertFalse(self.path.exists())

    def test_mismatched_page_number_preserves_previously_exported_rows(self):
        first = page([resource("A")], 2, False)
        wrong_page = page([resource("B")], 2)
        wrong_page["meta"]["pageNumber"] = 1
        with self.assertRaisesRegex(RuntimeError, "requested page did not advance"):
            self.download([first, wrong_page])
        self.assertEqual(self.ids(), ["A"])

    def test_shrinking_window_cannot_silently_reduce_initial_total(self):
        a, b = [resource(item) for item in "AB"]
        with self.assertRaisesRegex(RuntimeError, "fell below the initial total"):
            self.download([page([a], 3), page([a, b], 2)])
        self.assertEqual(self.ids(), ["A", "B"])

    def test_invalid_cursor_preserves_export_from_first_window(self):
        with self.assertRaisesRegex(RuntimeError, "invalid API cursor timestamp"):
            self.download([page([resource("A", "2021-04-20T19:46:27")], 2)])
        self.assertEqual(self.ids(), ["A"])
