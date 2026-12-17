import csv
import logging
import math
import sqlite3
from collections.abc import Iterable, Mapping, Sequence
from types import TracebackType
from typing import Self, cast

import requests

from . import _exports as exports
from ._config import API_BASE, DETAIL_BATCH_SIZE, PAGE_SIZE, RATE_LIMIT_WAIT_SECONDS
from ._errors import IncompleteDownloadError, InvalidResponseError
from ._http import get_response, is_duplicated_on_server, remaining_requests
from ._models import (
    RESOURCE_ID_COLUMNS,
    DownloadSummary,
    ExportRow,
    FilePath,
    JSONValue,
    PartialDownloadSummary,
    QueryParams,
    RequestParams,
    Resource,
    ResourceCollection,
    ResourceType,
    resource_collection,
)
from ._pagination import iter_header_pages
from ._validation import detail_resource, included_attachments, search_total

logger = logging.getLogger(__name__)


class CommentsDownloader:
    """This class is used for downloading dockets, documents, and comments from Regulations.gov

    It can be used in very general ways, by getting the raw JSON from the API, or in a more common way,
    downloading the "headers" and "details" of items in bulk.
    """

    def __init__(
        self, api_key: str, *, rate_limit_wait_seconds: float = RATE_LIMIT_WAIT_SECONDS
    ) -> None:
        if not math.isfinite(rate_limit_wait_seconds) or rate_limit_wait_seconds < 0:
            raise ValueError("rate_limit_wait_seconds must be finite and non-negative")
        self.api_key = api_key
        self._rate_limit_wait_seconds = rate_limit_wait_seconds
        self._session = requests.Session()

    def close(self) -> None:
        """Release pooled HTTP connections."""
        self._session.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def get_requests_remaining(self) -> int | None:
        """Make one request and return its reported remaining quota, if provided."""
        response = get_response(
            self._session,
            self.api_key,
            self._rate_limit_wait_seconds,
            f"{API_BASE}/documents/FDA-2009-N-0501-0012",
        )
        return remaining_requests(response)

    def get_request_json(
        self,
        endpoint: str,
        params: RequestParams | None = None,
        print_remaining_requests: bool = False,
        wait_for_rate_limits: bool = False,
        skip_duplicates: bool = False,
    ) -> JSONValue:
        """Return API JSON and optionally retry while a short rate-limit wait fits the retry budget.

        Collection requests with mapping parameters default to the maximum page size.
        Set print_remaining_requests to report the remaining quota at log level INFO.
        HTTP errors retain their original response, even when the body isn't JSON.
        """
        if (params is None or isinstance(params, Mapping)) and (
            endpoint.rstrip("/").rsplit("/", 1)[-1] in RESOURCE_ID_COLUMNS
        ):
            params = {"page[size]": PAGE_SIZE, **(params or {})}
        response = get_response(
            self._session,
            self.api_key,
            self._rate_limit_wait_seconds,
            endpoint,
            params,
            wait_for_rate_limits,
            skip_duplicates,
        )
        remaining = remaining_requests(response)
        if print_remaining_requests and remaining is not None:
            logger.info("(Requests left: %d)", remaining)
        return cast(JSONValue, response.json())

    def get_items_count(self, data_type: ResourceType, params: QueryParams) -> int:
        """Gets the number of items returned by a request in the totalElements attribute.

        Args:
            data_type (str): One of "dockets", "documents", or "comments".
            params (dict): Parameters to specify to the endpoint request for the query. See details
                on available parameters at https://open.gsa.gov/api/regulationsgov/.

        Returns:
            int: Number of items returned by request
        """
        # make sure the data_type is plural
        collection = resource_collection(data_type)

        endpoint = f"{API_BASE}/{collection}"
        return search_total(self.get_request_json(endpoint, params=params), endpoint)

    def gather_headers(
        self,
        data_type: ResourceType,
        params: QueryParams,
        db_filename: FilePath | None = None,
        csv_filename: FilePath | None = None,
        max_items: int | None = None,
        verbose: bool = True,
    ) -> None:
        """Export up to max_items unique search results, or all matches when omitted.

        The bulk paginator uses stable ascending order, inclusive Eastern-time
        cursor filters and the API's own page boundaries. A RuntimeError
        indicates incomplete retrieval. Already written pages are retained.
        """
        self._require_output(db_filename, csv_filename)
        collection = resource_collection(data_type)
        if max_items is not None and max_items < 0:
            raise ValueError("max_items must be non-negative")
        if max_items == 0:
            return
        with exports.database(db_filename) as conn:
            count = 0
            try:
                for page in iter_header_pages(self.get_request_json, collection, params, max_items):
                    data = exports.get_processed_data(page, RESOURCE_ID_COLUMNS[collection])
                    self._output_data(
                        data, collection + "_header", conn=conn, csv_filename=csv_filename
                    )
                    count += len(data)
                    if verbose:
                        logger.info("%d unique %s retrieved", count, collection)
            except BaseException as error:
                if count:
                    try:
                        exports.remove_duplicates_from_csv(collection, csv_filename)
                    except Exception as cleanup_error:
                        error.add_note(f"Could not consolidate the partial CSV: {cleanup_error}")
                raise
            else:
                if count:
                    exports.remove_duplicates_from_csv(collection, csv_filename)
        if verbose:
            logger.info("Finished: %d unique %s collected", count, collection)

    def gather_details(
        self,
        data_type: ResourceType,
        ids: Iterable[str],
        db_filename: FilePath | None = None,
        csv_filename: FilePath | None = None,
        insert_every_n_rows: int = DETAIL_BATCH_SIZE,
        skip_duplicates: bool = True,
        skip_missing: bool = False,
    ) -> DownloadSummary:
        """Export detail records and return a summary of collected and skipped IDs.

        Bulk callers can opt to skip missing IDs. Other HTTP errors are raised.
        """
        self._require_output(db_filename, csv_filename)
        collection = resource_collection(data_type)
        if insert_every_n_rows < 1:
            raise ValueError("insert_every_n_rows must be positive")
        with exports.database(db_filename) as conn:
            return self._gather_details(
                collection,
                ids,
                conn,
                csv_filename,
                insert_every_n_rows,
                skip_duplicates,
                skip_missing,
            )

    def _gather_details(
        self,
        collection: ResourceCollection,
        ids: Iterable[str],
        conn: sqlite3.Connection | None,
        csv_filename: FilePath | None,
        insert_every_n_rows: int = DETAIL_BATCH_SIZE,
        skip_duplicates: bool = True,
        skip_missing: bool = False,
        relationships: Mapping[str, JSONValue] | None = None,
    ) -> DownloadSummary:
        id_col = RESOURCE_ID_COLUMNS[collection]
        data: list[ExportRow] = []
        includes_attachments = collection in ("comments", "documents")
        collected: list[str] = []
        missing: list[str] = []
        duplicates: list[str] = []

        def write_batch() -> None:
            self._output_data(data, collection + "_detail", conn=conn, csv_filename=csv_filename)
            data.clear()

        seen_ids: set[str] = set()
        pending_ids = iter(ids)
        while True:
            item_id: str | None = None
            try:
                try:
                    item_id = next(pending_ids)
                except StopIteration:
                    break
                if item_id in seen_ids:
                    continue
                seen_ids.add(item_id)
                endpoint = f"{API_BASE}/{collection}/{item_id}"
                result = self.get_request_json(
                    endpoint,
                    params={"include": "attachments"} if includes_attachments else None,
                    wait_for_rate_limits=True,
                    skip_duplicates=skip_duplicates,
                )
                if skip_duplicates and is_duplicated_on_server(result):
                    duplicates.append(item_id)
                    continue
                resource = self._with_relationships(
                    detail_resource(result, endpoint, item_id), relationships
                )
                attachments = (
                    [included_attachments(result, endpoint)] if includes_attachments else None
                )
                processed = exports.get_processed_data([resource], id_col, attachments)
            except (Exception, KeyboardInterrupt) as error:
                if (
                    skip_missing
                    and item_id is not None
                    and isinstance(error, requests.HTTPError)
                    and error.response is not None
                    and error.response.status_code == 404
                ):
                    missing.append(item_id)
                    continue
                if data:
                    try:
                        write_batch()
                    except Exception as write_error:
                        raise write_error from error
                if isinstance(error, IncompleteDownloadError):
                    error.partial_summary = PartialDownloadSummary(
                        tuple(collected), tuple(missing), tuple(duplicates)
                    )
                raise
            data.extend(processed)
            collected.append(item_id)
            if len(data) == insert_every_n_rows:
                write_batch()
        if data:
            write_batch()

        logger.info("Finished: %d unique %s collected", len(collected), collection)
        if missing:
            logger.warning("Incomplete download. Missing detail IDs: %s", ", ".join(missing))
        if duplicates:
            logger.warning(
                "Incomplete download. Duplicate IDs on server: %s", ", ".join(duplicates)
            )
        return DownloadSummary(tuple(collected), tuple(missing), tuple(duplicates))

    @staticmethod
    def _require_output(db_filename: FilePath | None, csv_filename: FilePath | None) -> None:
        if db_filename is None and csv_filename is None:
            raise ValueError("Must specify either a database file name or CSV filename")

    @staticmethod
    def _with_relationships(
        resource: Resource, relationships: Mapping[str, JSONValue] | None
    ) -> Resource:
        if not relationships:
            return resource
        attributes = dict(resource["attributes"])
        for key, value in relationships.items():
            if attributes.get(key) in (None, ""):
                attributes[key] = value
        updated = resource.copy()
        updated["attributes"] = attributes
        return updated

    def _get_document(self, document_id: str) -> Resource:
        endpoint = f"{API_BASE}/documents/{document_id}"
        response = self.get_request_json(endpoint, wait_for_rate_limits=True)
        return detail_resource(response, endpoint, document_id)

    def _gather_document_comments(
        self,
        document: Resource,
        conn: sqlite3.Connection | None,
        csv_filename: FilePath | None,
        seen_ids: set[str],
    ) -> DownloadSummary:
        document_id = document["id"]
        attributes = document["attributes"]
        object_id = attributes.get("objectId")
        if not isinstance(object_id, str) or not object_id:
            raise InvalidResponseError(
                f"Incomplete download: document {document_id} lacks an internal objectId"
            )
        relationships: dict[str, JSONValue] = {
            "commentOnDocumentId": document_id,
            "commentOn": object_id,
        }
        if attributes.get("docketId"):
            relationships["docketId"] = attributes["docketId"]

        ids = []
        for page in iter_header_pages(
            self.get_request_json, "comments", {"filter[commentOnId]": object_id}
        ):
            unique = []
            for resource in page:
                if resource["id"] not in seen_ids:
                    seen_ids.add(resource["id"])
                    ids.append(resource["id"])
                    unique.append(self._with_relationships(resource, relationships))
            if conn is not None and unique:
                data = exports.get_processed_data(unique, "commentId")
                self._output_data(data, "comments_header", conn=conn)

        return self._gather_details(
            "comments",
            ids,
            conn,
            csv_filename,
            skip_missing=True,
            relationships=relationships,
        )

    def gather_comments_by_document(
        self,
        document_id: str,
        db_filename: FilePath | None = None,
        csv_filename: FilePath | None = None,
    ) -> DownloadSummary:
        """Export publicly retrievable comments for a public document ID."""
        self._require_output(db_filename, csv_filename)
        document = self._get_document(document_id)
        with exports.database(db_filename) as conn:
            return self._gather_document_comments(document, conn, csv_filename, set())

    def gather_comments_by_docket(
        self,
        docket_id: str,
        db_filename: FilePath | None = None,
        csv_filename: FilePath | None = None,
    ) -> DownloadSummary:
        """Export publicly retrievable comments for the documents in a docket."""
        self._require_output(db_filename, csv_filename)
        parents: list[Resource] = []
        with exports.database(db_filename) as conn:
            for page in iter_header_pages(
                self.get_request_json, "documents", {"filter[docketId]": docket_id}
            ):
                documents = []
                for document in page:
                    if not document["attributes"].get("objectId"):
                        detail = self._get_document(document["id"])
                        document = self._with_relationships(
                            document, {"objectId": detail["attributes"].get("objectId")}
                        )
                    document = self._with_relationships(document, {"docketId": docket_id})
                    documents.append(document)
                    parents.append(
                        {
                            "id": document["id"],
                            "attributes": {
                                "objectId": document["attributes"].get("objectId"),
                                "docketId": document["attributes"]["docketId"],
                            },
                        }
                    )
                if conn is not None:
                    data = exports.get_processed_data(documents, "documentId")
                    self._output_data(data, "documents_header", conn=conn)

            if not parents:
                raise ValueError(f"Docket {docket_id} has no documents")

            seen_ids: set[str] = set()
            collected: list[str] = []
            missing: list[str] = []
            duplicates: list[str] = []
            for parent in parents:
                try:
                    summary = self._gather_document_comments(parent, conn, csv_filename, seen_ids)
                except IncompleteDownloadError as error:
                    partial = error.partial_summary or DownloadSummary((), (), ())
                    error.partial_summary = PartialDownloadSummary(
                        (*collected, *partial.collected_ids),
                        (*missing, *partial.missing_ids),
                        (*duplicates, *partial.duplicate_ids),
                    )
                    raise
                collected.extend(summary.collected_ids)
                missing.extend(summary.missing_ids)
                duplicates.extend(summary.duplicate_ids)
            logger.info(
                "Docket %s: collected %d unique comments from %d documents",
                docket_id,
                len(collected),
                len(parents),
            )
            return DownloadSummary(tuple(collected), tuple(missing), tuple(duplicates))

    def get_ids_from_csv(
        self, csv_filename: FilePath, data_type: ResourceType, unique: bool = False
    ) -> list[str]:
        """Get IDs for dockets, documents, or comments in a given CSV. Assumes that the header row
        exists in the file and that the ID column is named one of docketId, documentId, or commentId.

        Note: the CSV could be very large, so we don't load the whole thing into memory, but instead
        loop over it one row at a time.

        Args:
            csv_filename (str): Name (optionally with path) of the CSV file with the data
            data_type (str): One of "dockets", "documents", or "comments".
            unique (bool, optional): Whether to remove duplicates, making the list of IDs unique.
                Defaults to False so that the IDs are returned in the same order and number as the
                input file.

        Returns:
            list of str: IDs for the given data_type from the specified csv_filename
        """
        # make sure the data_type is NOT plural before adding Id
        id_column = RESOURCE_ID_COLUMNS[resource_collection(data_type)]
        ids = []
        with open(csv_filename, encoding="utf8", newline="") as source:
            reader = csv.reader(source, strict=True)
            try:
                columns = exports.next_csv_row(reader)
                if columns is not None:
                    if id_column not in columns:
                        raise ValueError(f"Missing id column {id_column} in {csv_filename}")
                    id_column_index = columns.index(id_column)
                    for row in iter(lambda: exports.next_csv_row(reader), None):
                        if len(row) != len(columns):
                            raise ValueError(f"Malformed CSV row in {csv_filename}")
                        ids.append(row[id_column_index])
            except csv.Error as error:
                raise ValueError(f"Malformed CSV row in {csv_filename}: {error}") from error

        return list(dict.fromkeys(ids)) if unique else ids

    def _output_data(
        self,
        data: Sequence[ExportRow],
        table_name: str,
        conn: sqlite3.Connection | None = None,
        csv_filename: FilePath | None = None,
    ) -> None:
        if conn is not None:
            exports.insert_data(data, table_name, conn)
        if csv_filename is not None:
            try:
                exports.write_to_csv(data, csv_filename, table_name)
            except (Exception, KeyboardInterrupt) as error:
                if conn is not None:
                    error.add_note(
                        f"SQLite committed this {table_name} batch before the CSV write failed."
                    )
                raise
