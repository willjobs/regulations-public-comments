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
