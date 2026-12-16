import csv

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
