import csv
import runpy
import sys
from pathlib import Path

import pytest
import responses
from responses import matchers

from regulations_public_comments import CommentsDownloader, DownloadSummary
from regulations_public_comments.cli import main

API = "https://api.regulations.gov/v4"


def test_public_exports():
    assert CommentsDownloader.__name__ == "CommentsDownloader"
    assert DownloadSummary(("C",), (), ()).complete


@pytest.mark.parametrize("args", [[], ["--docket", "D"], ["--document", "D", "--docket", "D"]])
def test_cli_usage_errors(args, monkeypatch):
    monkeypatch.delenv("REGULATIONS_GOV_API_KEY", raising=False)
    with pytest.raises(SystemExit) as error:
        main(args)
    assert error.value.code == 2


def test_cli_help(capsys):
    with pytest.raises(SystemExit) as result:
        main(["--help"])
    assert result.value.code == 0
    assert "REGULATIONS_GOV_API_KEY" in capsys.readouterr().out


@pytest.mark.parametrize(
    "key_args,expected_key", [([], "env-key"), (["--key", "cli-key"], "cli-key")]
)
@responses.activate
def test_cli_exports_document_comments(key_args, expected_key, monkeypatch, tmp_path):
    monkeypatch.setenv("REGULATIONS_GOV_API_KEY", "env-key")
    monkeypatch.chdir(tmp_path)
    auth = matchers.header_matcher({"X-Api-Key": expected_key})
    responses.get(
        f"{API}/documents/D-1",
        json={"data": {"id": "D-1", "attributes": {"objectId": "internal", "docketId": "D"}}},
        match=[auth],
    )
    responses.get(
        f"{API}/comments",
        json={
            "data": [{"id": "C-1", "attributes": {}}],
            "meta": {"pageNumber": 1, "totalElements": 1, "lastPage": True},
        },
        match=[
            auth,
            matchers.query_param_matcher(
                {
                    "filter[commentOnId]": "internal",
                    "page[number]": "1",
                    "page[size]": "250",
                    "sort": "lastModifiedDate,documentId",
                }
            ),
        ],
    )
    responses.get(
        f"{API}/comments/C-1",
        json={"data": {"id": "C-1", "attributes": {"comment": "public comment"}}},
        match=[auth, matchers.query_param_matcher({"include": "attachments"})],
    )

    assert main([*key_args, "--document", "D-1"]) == 0
    with (tmp_path / "D-1.csv").open(newline="", encoding="utf-8") as source:
        (row,) = csv.DictReader(source)
    assert row["comment"] == "public comment"
    assert row["commentOnDocumentId"] == "D-1"


@responses.activate
def test_cli_exports_docket_and_reports_missing_comments(monkeypatch, tmp_path, capsys):
    monkeypatch.chdir(tmp_path)
    responses.get(
        f"{API}/documents",
        json={
            "data": [{"id": "D-1", "attributes": {"objectId": "internal"}}],
            "meta": {"totalElements": 1, "lastPage": True},
        },
        match=[matchers.query_param_matcher({"filter[docketId]": "D"}, strict_match=False)],
    )
    responses.get(
        f"{API}/comments",
        json={
            "data": [{"id": "C-1", "attributes": {}}, {"id": "C-2", "attributes": {}}],
            "meta": {"totalElements": 2, "lastPage": True},
        },
        match=[
            matchers.query_param_matcher({"filter[commentOnId]": "internal"}, strict_match=False)
        ],
    )
    responses.get(
        f"{API}/comments/C-1",
        json={"data": {"id": "C-1", "attributes": {"comment": "available"}}},
    )
    responses.get(f"{API}/comments/C-2", status=404)

    assert main(["--key", "demo", "--docket", "D"]) == 1
    assert "Missing detail IDs: C-2" in capsys.readouterr().out
    with (tmp_path / "D.csv").open(newline="", encoding="utf-8") as source:
        (row,) = csv.DictReader(source)
    assert (row["commentId"], row["docketId"], row["commentOnDocumentId"]) == ("C-1", "D", "D-1")


@pytest.mark.parametrize("status,retry_after", [(429, "7200"), (429, None), (403, "7200")])
@responses.activate
def test_cli_reports_http_failures(status, retry_after, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("regulations_public_comments._http.time.sleep", lambda _: None)
    headers = {"Retry-After": retry_after} if retry_after is not None else {}
    responses.get(f"{API}/documents/D-1", status=status, headers=headers)

    assert main(["--key", "demo", "--document", "D-1"]) == 1
    error = capsys.readouterr().err
    assert f"Download failed: {status}" in error
    if status == 429 and retry_after:
        assert f"Retry-After: {retry_after}" in error
    else:
        assert "Retry-After:" not in error
    assert not (tmp_path / "D-1.csv").exists()
    assert len(responses.calls) == (4 if status == 429 and retry_after is None else 1)


@pytest.mark.parametrize("entrypoint", ["module", "compatibility script"])
def test_python_entrypoints_show_help(entrypoint, capsys, monkeypatch):
    monkeypatch.setattr(sys, "argv", [entrypoint, "--help"])
    with pytest.raises(SystemExit) as result:
        if entrypoint == "module":
            runpy.run_module("regulations_public_comments", run_name="__main__")
        else:
            runpy.run_path(
                str(Path(__file__).resolve().parents[1] / "comments_downloader.py"),
                run_name="__main__",
            )
    assert result.value.code == 0
    assert "--docket" in capsys.readouterr().out


@responses.activate
def test_cli_reports_malformed_existing_csv(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "D-1.csv"
    original = b'commentId,comment\nC-0,"interrupted'
    target.write_bytes(original)
    responses.get(
        f"{API}/documents/D-1",
        json={"data": {"id": "D-1", "attributes": {"objectId": "internal"}}},
    )
    responses.get(
        f"{API}/comments",
        json={
            "data": [{"id": "C-1", "attributes": {}}],
            "meta": {"totalElements": 1, "lastPage": True},
        },
    )
    responses.get(f"{API}/comments/C-1", json={"data": {"id": "C-1", "attributes": {}}})

    assert main(["--key", "demo", "--document", "D-1"]) == 1
    assert "Malformed CSV row in D-1.csv" in capsys.readouterr().err
    assert target.read_bytes() == original
