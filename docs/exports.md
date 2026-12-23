# CSV and SQLite exports

The Regulations.gov search endpoints return what I call *headers*. These have fields like the ID and title. To see the plain text of a comment, get its *details*. The detail endpoint takes one public ID at a time.

Use `db_filename` for SQLite, `csv_filename` for CSV, or both. There are six SQLite tables, one header table and one detail table for each of dockets, documents, and comments. The [column lists](export-columns.md) come from the package schema. `sqltime` records when a row was first inserted into SQLite.

A docket download lists documents by `filter[docketId]`, then finds comments using each document's internal `objectId` in `filter[commentOnId]`. The public document ID is stored as `commentOnDocumentId` when known. Look in `comments_detail` for the text and `documents_header` for the document listing.

Comment and document detail rows have two attachment fields. `attachmentLinks` contains URLs separated by pipes. `attachments` is JSON with attachment IDs and format metadata. To retrieve the file bytes, use the [Mirrulations download examples](examples.md#how-do-i-download-comment-attachments). The `rawAttributes` JSON column preserves extra API fields and distinguishes missing fields from explicit nulls. It can include parent relationships filled in during traversal.

## What happens if I use the same filename again?

- A header CSV keeps the latest fetched row for each public ID and preserves populated columns you added to the file. IDs from earlier searches can still be in the file.
- A detail CSV appends rows. Rerunning an export can add the same IDs again.
- SQLite refreshes rows by public ID and keeps their original `sqltime`.

Existing CSV headers gain any missing columns while keeping their order. CSVs preserve quoted line breaks in comments. Use one writer per CSV. Existing SQLite tables gain missing columns as needed.

When you export to both formats, each batch commits to SQLite first. If the CSV write fails after that commit, `get_download_failure(error)` can report the IDs written only to SQLite. See [large downloads](large-downloads.md#what-was-saved-if-the-download-stopped).
