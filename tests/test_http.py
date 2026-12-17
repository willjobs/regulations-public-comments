import csv
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from unittest.mock import Mock, patch

import requests

from regulations_public_comments import CommentsDownloader

URL = "https://api.regulations.gov/v4/comments"
DUPLICATE = {"errors": [{"status": "500", "detail": "Incorrect result size: expected 1, actual 2"}]}


def response(status, payload, headers=None):
    result = requests.Response()
    result.status_code = status
    result.url = URL
    result._content = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    result.headers.update(headers or {})
    return result


class HTTPTests(unittest.TestCase):
    def setUp(self):
        no_network = patch(
            "requests.adapters.HTTPAdapter.send",
            side_effect=AssertionError("unexpected network request"),
        )
        no_network.start()
        self.addCleanup(no_network.stop)
        with patch("regulations_public_comments.downloader.requests.Session") as session:
            self.client = CommentsDownloader("secret")
            self.get = session.return_value.get

    def test_status_and_optional_headers_are_preserved(self):
        self.get.side_effect = [response(200, {"data": []}), response(403, b"<html>denied</html>")]
        self.assertEqual(self.client.get_request_json(URL, params={"page[size]": 5}), {"data": []})
        kwargs = self.get.call_args.kwargs
        self.assertTrue(kwargs.get("verify", True))
        self.assertIn("timeout", kwargs)
        self.assertEqual(kwargs["params"]["page[size]"], 5)
        self.assertEqual(kwargs["headers"]["X-Api-Key"], "secret")
        with self.assertRaises(requests.HTTPError) as error:
            self.client.get_request_json(URL)
        self.assertEqual(error.exception.response.status_code, 403)
        self.assertEqual(self.get.call_count, 2)

    def test_rate_wait_honors_seconds_and_http_date(self):
        for retry_after in ("10", format_datetime(datetime.fromtimestamp(110, UTC), usegmt=True)):
            with self.subTest(retry_after=retry_after):
                self.get.side_effect = [
                    response(429, {"error": {}}, {"Retry-After": retry_after}),
                    response(200, {}),
                ]
                with (
                    patch("regulations_public_comments.downloader.time.time", return_value=100),
                    patch("regulations_public_comments.downloader.time.sleep") as delay,
                ):
                    self.client.get_request_json(URL, wait_for_rate_limits=True)
                delay.assert_called_once_with(10)

    def test_rate_limit_over_budget_raises_without_early_retry(self):
        self.get.return_value = response(
            429, {"error": {"code": "OVER_RATE_LIMIT"}}, {"Retry-After": "77401"}
        )
        with (
            patch("regulations_public_comments.downloader.time.sleep") as delay,
            self.assertRaises(requests.HTTPError) as error,
        ):
            self.client.get_request_json(URL, wait_for_rate_limits=True)
        self.assertEqual(error.exception.response.status_code, 429)
        self.assertEqual(self.get.call_count, 1)
        delay.assert_not_called()

    def test_hourly_rate_wait_and_configured_disable(self):
        self.get.side_effect = [response(429, {}, {"Retry-After": "3600"}), response(200, {})]
        with patch("regulations_public_comments.downloader.time.sleep") as delay:
            self.assertEqual(self.client.get_request_json(URL, wait_for_rate_limits=True), {})
        delay.assert_called_once_with(3600)

        with patch("regulations_public_comments.downloader.requests.Session") as session:
            client = CommentsDownloader("secret", rate_limit_wait_seconds=0)
        session.return_value.get.return_value = response(429, {}, {"Retry-After": "0"})
        with (
            patch("regulations_public_comments.downloader.time.sleep") as delay,
            self.assertRaises(requests.HTTPError),
        ):
            client.get_request_json(URL, wait_for_rate_limits=True)
        delay.assert_not_called()
        session.return_value.get.assert_called_once()

    def test_rate_limit_without_retry_after_uses_bounded_fallback(self):
        self.get.side_effect = [response(429, {}), response(200, {})]
        with patch("regulations_public_comments.downloader.time.sleep") as delay:
            self.assertEqual(self.client.get_request_json(URL, wait_for_rate_limits=True), {})
        delay.assert_called_once_with(1200)

    def test_terminal_rate_limit_flushes_pending_details_preserving_http_error(self):
        terminal = response(429, {"error": {"code": "OVER_RATE_LIMIT"}}, {"Retry-After": "77401"})
        self.get.side_effect = [
            response(200, {"data": {"id": "valid", "attributes": {"comment": "saved"}}}),
            terminal,
        ]
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "comments.csv"
            db = Path(folder) / "comments.db"
            with (
                patch("regulations_public_comments.downloader.time.sleep") as delay,
                self.assertRaises(requests.HTTPError) as error,
            ):
                self.client.gather_details(
                    "comments", ["valid", "limited"], db_filename=db, csv_filename=output
                )
            self.assertIs(error.exception.response, terminal)
            delay.assert_not_called()
            with output.open(newline="") as file:
                self.assertEqual(
                    [(r["commentId"], r["comment"]) for r in csv.DictReader(file)],
                    [("valid", "saved")],
                )
            with closing(sqlite3.connect(db)) as conn, conn:
                self.assertEqual(
                    conn.execute("SELECT commentId, comment FROM comments_detail").fetchall(),
                    [("valid", "saved")],
                )

    def test_terminal_validation_error_flushes_pending_details(self):
        self.get.side_effect = [
            response(200, {"data": {"id": "valid", "attributes": {"comment": "saved"}}}),
            response(200, {"data": {"id": "unexpected", "attributes": {}}}),
        ]
        saved = []
        self.client._output_data = Mock(
            side_effect=lambda rows, *args, **kwargs: saved.extend(rows)
        )
        with self.assertRaisesRegex(RuntimeError, "returned ID unexpected for invalid"):
            self.client.gather_details("comments", ["valid", "invalid"], csv_filename="unused")
        self.client._output_data.assert_called_once()
        self.assertEqual(saved[0]["commentId"], "valid")

    def test_sink_failure_is_not_retried(self):
        self.get.return_value = response(200, {"data": {"id": "valid", "attributes": {}}})
        self.client._output_data = Mock(side_effect=OSError("disk full"))
        with self.assertRaisesRegex(OSError, "disk full"):
            self.client.gather_details(
                "comments", ["valid"], csv_filename="unused", insert_every_n_rows=1
            )
        self.client._output_data.assert_called_once()

    def test_transient_gateway_failure_retries(self):
        self.get.side_effect = [requests.Timeout(), response(503, b"upstream"), response(200, {})]
        with patch("regulations_public_comments.downloader.time.sleep"):
            self.assertEqual(self.client.get_request_json(URL), {})
        self.assertEqual(self.get.call_count, 3)

    def test_historical_duplicate_uses_opt_in_and_never_retries(self):
        self.get.return_value = response(500, DUPLICATE)
        self.assertEqual(self.client.get_request_json(URL + "/id", skip_duplicates=True), DUPLICATE)
        with self.assertRaises(requests.HTTPError):
            self.client.get_request_json(URL + "/id", skip_duplicates=False)
        self.assertEqual(self.get.call_count, 2)

    def test_details_account_for_duplicate_and_missing_ids(self):
        self.get.side_effect = [
            response(500, DUPLICATE),
            response(404, {"errors": [{"status": "404", "title": "Missing"}]}),
            response(200, {"data": {"id": "valid", "attributes": {}}}),
        ]
        self.client._output_data = Mock()
        summary = self.client.gather_details(
            "comments",
            ["duplicate", "missing", "valid", "valid"],
            csv_filename="unused",
            skip_missing=True,
        )
        self.assertEqual(summary.collected_ids, ("valid",))
        self.assertEqual(summary.duplicate_ids, ("duplicate",))
        self.assertEqual(summary.missing_ids, ("missing",))
        self.assertFalse(summary.complete)
        self.assertEqual(self.get.call_count, 3)

    def test_details_fail_immediately_on_permanent_error(self):
        self.get.return_value = response(404, {})
        with self.assertRaises(requests.HTTPError):
            self.client.gather_details("comments", ["missing"], csv_filename="unused")
        self.get.assert_called_once()

    def test_transport_retries_stop_after_four_attempts(self):
        failure = requests.ConnectionError("connection lost")
        self.get.side_effect = failure
        with (
            patch("regulations_public_comments.downloader.time.sleep") as delay,
            self.assertRaises(requests.ConnectionError) as error,
        ):
            self.client.get_request_json(URL)
        self.assertIs(error.exception, failure)
        self.assertEqual(self.get.call_count, 4)
        self.assertEqual([call.args for call in delay.call_args_list], [(1,), (2,), (4,)])

    def test_tls_failure_is_not_retried(self):
        failure = requests.exceptions.SSLError("certificate rejected")
        self.get.side_effect = failure
        with (
            patch("regulations_public_comments.downloader.time.sleep") as delay,
            self.assertRaises(requests.exceptions.SSLError) as error,
        ):
            self.client.get_request_json(URL)
        self.assertIs(error.exception, failure)
        self.get.assert_called_once()
        delay.assert_not_called()

    def test_non_json_server_error_with_invalid_retry_after_uses_backoff(self):
        self.get.side_effect = [
            response(500, b"<html>upstream</html>", {"Retry-After": "invalid"}),
            response(200, {"data": []}),
        ]
        with patch("regulations_public_comments.downloader.time.sleep") as delay:
            self.assertEqual(self.client.get_request_json(URL), {"data": []})
        delay.assert_called_once_with(1)

    def test_rate_limit_wait_budget_is_cumulative(self):
        terminal = response(429, {}, {"Retry-After": "2000"})
        self.get.side_effect = [response(429, {}, {"Retry-After": "1800"}), terminal]
        with (
            patch("regulations_public_comments.downloader.time.sleep") as delay,
            self.assertRaises(requests.HTTPError) as error,
        ):
            self.client.get_request_json(URL, wait_for_rate_limits=True)
        self.assertIs(error.exception.response, terminal)
        self.assertEqual(self.get.call_count, 2)
        delay.assert_called_once_with(1800)

    def test_quota_returns_integer_or_none(self):
        for headers, expected in (
            ({"X-RateLimit-Remaining": "0"}, 0),
            ({"X-RateLimit-Remaining": "unknown"}, None),
            ({}, None),
        ):
            with self.subTest(headers=headers):
                self.get.return_value = response(200, {}, headers)
                self.assertEqual(self.client.get_requests_remaining(), expected)
