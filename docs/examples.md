# Examples

Set `REGULATIONS_GOV_API_KEY` in your environment before running these examples. See the [quick start](../README.md#quick-start) for installation and key setup. The [notebook](../examples/Examples.ipynb) has versions you can run and inspect with pandas.

## How do I download comments for a document?

If you have a document ID, pass it to `gather_comments_by_document`. I'm writing to SQLite here so I can look at the comment text with a SQL query.

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    summary = downloader.gather_comments_by_document(
        "FDA-2009-N-0501-0012",
        db_filename="comments.db",
    )

print(len(summary.collected_ids), "comments collected")
print("Complete:", summary.complete)
```

Open `comments.db` in SQLite and run:

```sql
SELECT commentId, comment
FROM comments_detail
LIMIT 5;
```

If you run the download again, SQLite refreshes existing rows by comment ID. To get a CSV too, add `csv_filename="comments.csv"`.

## How do I download comments for a docket?

Use `gather_comments_by_docket` with a docket ID. The downloader lists the docket's documents, then looks up the public comments associated with each document.

```python
import os

from regulations_public_comments import CommentsDownloader

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    summary = downloader.gather_comments_by_docket(
        "FDA-2021-N-0270",
        csv_filename="FDA-2021-N-0270.csv",
    )
    print(summary.complete, summary.missing_ids, summary.duplicate_ids)
```

The comment text is in the `comment` column of the CSV. The API can expose fewer public records than the number of submissions an agency received. [Regulations.gov data limitations](https://open.gsa.gov/api/regulationsgov/#data-limitations)

## Can I download comments without an API key?

Yes, from [Mirrulations](https://registry.opendata.aws/mirrulations/), a public copy of Regulations.gov data. The API remains the official source. The archive can lag behind it, and a later withdrawal or edit may not be reflected. This needs the current source rather than the 2.0.0 release. From a source checkout:

```sh
uv run regulations-public-comments --source mirrulations --docket FDA-2021-N-0270
```

In Python, `MirrulationsDownloader` has the same `iter_comments_by_*` and `gather_comments_by_*` methods for documents and dockets as `CommentsDownloader`:

```python
from regulations_public_comments import MirrulationsDownloader

with MirrulationsDownloader() as downloader:
    summary = downloader.gather_comments_by_docket("FDA-2021-N-0270", db_filename="comments.db")
    print(summary.complete, summary.missing_ids)
```

Rows in `comments_detail` and in the CSV have the same columns as an API download. There are some differences:

- Comments that the archive marks as withdrawn are left out. Rows already saved in a file are not removed.
- Comments come in the order of the SHA-256 digests of their IDs, so the first rows are a random sample.
- The `comments_header` and `documents_header` tables are not filled.
- A comment with a file that cannot be read, or that the archive marks as unavailable because it could not fetch it, is listed in `missing_ids`. For a document download, this includes every such comment in the docket, since it cannot be matched to a document.
- A docket or document that the archive does not have raises `DownloaderError`.

See the citation below if you use the archive.

## How do I download comment attachments?

The comment detail export saves attachment URLs in `attachmentLinks` and format metadata in
`attachments`. The CLI uses those fields to download public comment files from the
Mirrulations mirror. Run these commands from the current source checkout with uv installed:

```sh
uv run regulations-public-comments --document EPA-HQ-OAR-2004-0082-0001 --attachments-dir files
uv run regulations-public-comments --from-csv comments.csv --attachments-dir files
uv run regulations-public-comments --from-sqlite comments.db --attachments-dir files
```

The first command also works with `--docket`. It needs a Regulations.gov API key to
retrieve comment metadata, unless you add `--source mirrulations`. Downloads from saved CSV or SQLite comment detail exports
require neither a Regulations.gov API key nor AWS credentials, and older exports with
just `attachmentLinks` work too. The CLI downloads all advertised public formats and
puts the files in comment-ID folders. The destination's `manifest.sqlite` database
records each file's URL, path, and result. Rerun with the same destination to skip
completed files and retry failed transfers. If an advertised file is missing from
the mirror, the command keeps the files it saved and exits with status 1.

### Download one file

Use the exported `agencyId`, `docketId`, and `commentId` and the filename at the end of the
attachment URL. For example, the PDF variant for comment `EPA-HQ-OAR-2004-0082-0050` is
`attachment_1.pdf`.

```sh
agency=EPA
docket=EPA-HQ-OAR-2004-0082
comment=EPA-HQ-OAR-2004-0082-0050
filename=attachment_1.pdf
mirror=https://mirrulations.s3.amazonaws.com

curl --fail --silent --show-error \
  --output "$comment-$filename" \
  "$mirror/raw-data/$agency/$docket/binary-$docket/comments_attachments/${comment}_$filename"
```

For the Word variant of this attachment, change `filename` to `attachment_1.docx`.
Mirrulations may lag Regulations.gov. An advertised file can be missing from the mirror.
[Mirror file layout](https://github.com/mirrulations/mirrulations/blob/main/docs/structure.md)

### Download a docket with files

Use the separate [Mirrulations Fetch tool](https://github.com/mirrulations/mirrulations-fetch)
to download a docket's mirrored text data and attachment files. With Git and uv installed:

```sh
uvx --from git+https://github.com/mirrulations/mirrulations-fetch.git \
  mirrulations-fetch EPA-HQ-OAR-2004-0082 --include-binary --output-folder mirrored-docket
```

The tool puts the binary files under `raw-data/binary-<docket-id>/comments_attachments/`
inside the downloaded docket folder. This command downloads the entire mirrored docket.

Mirrulations is maintained by Moravian University Computer Science. The archive requests this citation:

> mirrulations was accessed on December 23, 2026 from https://registry.opendata.aws/mirrulations.

[Mirrulations citation guidance](https://registry.opendata.aws/mirrulations/)

## What if I have several dockets or documents?

Here I'm writing one CSV per docket and putting everything into the same SQLite database. The CSV directory is created as needed.

```python
import os

from regulations_public_comments import CommentsDownloader

docket_ids = ["FDA-2009-N-0501", "EERE-2019-BT-STD-0036"]

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    for docket_id in docket_ids:
        summary = downloader.gather_comments_by_docket(
            docket_id,
            db_filename="comments.db",
            csv_filename=f"by-docket/{docket_id}.csv",
        )
        print(docket_id, len(summary.collected_ids), summary.complete)
```

For document IDs, use the same loop with `gather_comments_by_document` and name each CSV after the document. To count the saved comments by docket, run:

```sql
SELECT docketId, COUNT(*) AS comments
FROM comments_detail
GROUP BY docketId;
```

## How many comments match a query?

This is the EPA query from the notebook. It asks the API how many comments match the filters. The same method works with `"documents"` and `"dockets"` and their respective filters. [Regulations.gov API parameters](https://open.gsa.gov/api/regulationsgov/#api-calls)

```python
import os

from regulations_public_comments import CommentsDownloader

params = {
    "filter[postedDate][ge]": "2021-01-01",
    "filter[postedDate][le]": "2021-01-07",
    "filter[agencyId]": "EPA",
}

with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    print(downloader.get_items_count("comments", params))
```

## How do I get the full text for those matches?

Run this with the `params` from the previous example. Start with up to five matching headers, read the comment IDs out of the CSV, then fetch the details. Use fresh filenames if you've run this before. Header CSVs keep the latest row for each ID and can still contain rows from earlier runs.

```python
from pathlib import Path

headers = Path("epa-headers.csv")
with CommentsDownloader(os.environ["REGULATIONS_GOV_API_KEY"]) as downloader:
    downloader.gather_headers("comments", params, csv_filename=headers, max_items=5)
    if headers.exists():
        comment_ids = downloader.get_ids_from_csv(headers, "comments")
        summary = downloader.gather_details("comments", comment_ids, csv_filename="epa-details.csv")
        print(len(summary.collected_ids), summary.complete)
    else:
        print("No matches")
```

If there are matches, open `epa-details.csv` to see the `comment` column. Omit `max_items` to request all matching headers. Each detail takes its own request, so check the count first for a big query. See [large downloads](large-downloads.md) for quota and recovery behavior.
