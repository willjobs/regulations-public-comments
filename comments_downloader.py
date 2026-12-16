import sys
import os
import requests
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from dateutil import tz
import time
import csv
import json
import math
import tempfile
from contextlib import closing
from functools import lru_cache
from threading import Lock
from argparse import ArgumentParser

_CSV_READ_LOCK = Lock()
_COMMENT_RELATIONSHIPS = ("docketId", "commentOn", "commentOnDocumentId")


@dataclass(frozen=True)
class DownloadSummary:
    """Resources collected and IDs unavailable from the detail endpoint."""

    collected_ids: tuple
    missing_ids: tuple
    duplicate_ids: tuple

    @property
    def complete(self):
        return not (self.missing_ids or self.duplicate_ids)


class CommentsDownloader:
    """This class is used for downloading dockets, documents, and comments from Regulations.gov

    It can be used in very general ways, by getting the raw JSON from the API, or in a more common way,
    downloading the "headers" and "details" of items in bulk.
    """

    def __init__(self, api_key, *, rate_limit_wait_seconds=3600):
        if not math.isfinite(rate_limit_wait_seconds) or rate_limit_wait_seconds < 0:
            raise ValueError("rate_limit_wait_seconds must be finite and non-negative")
        self.api_key = api_key
        self._rate_limit_wait_seconds = rate_limit_wait_seconds
        self._session = requests.Session()

    def close(self):
        """Release pooled HTTP connections."""
        self._session.close()

    def _get_response(self, endpoint, params=None, wait_for_rate_limits=False, skip_duplicates=False):
        timeout = (10, 60)
        attempts = 4
        rate_waited = 0
        for attempt in range(attempts):
            try:
                response = self._session.get(
                    endpoint, headers={"X-Api-Key": self.api_key}, params=params, timeout=timeout
                )
            except requests.exceptions.SSLError:
                raise
            except (requests.Timeout, requests.ConnectionError):
                if attempt + 1 == attempts:
                    raise
                time.sleep(2 ** attempt)
                continue

            status = response.status_code
            if status == 500:
                try:
                    duplicate = self._is_duplicated_on_server(response.json())
                except ValueError:
                    duplicate = False
                if duplicate and skip_duplicates:
                    return response
                if duplicate:
                    response.raise_for_status()

            if attempt + 1 < attempts:
                if status == 429 and wait_for_rate_limits and self._rate_limit_wait_seconds:
                    delay = self._retry_delay(response.headers.get("Retry-After"))
                    if delay is None:
                        delay = 1200
                    if rate_waited + delay <= self._rate_limit_wait_seconds:
                        time.sleep(delay)
                        rate_waited += delay
                        continue
                elif status in (500, 502, 503, 504):
                    delay = self._retry_delay(response.headers.get("Retry-After"))
                    if delay is None:
                        delay = 2 ** attempt
                    if delay <= 60:
                        time.sleep(delay)
                        continue

            response.raise_for_status()
            return response

    @staticmethod
    def _retry_delay(value):
        """Return the server-specified wait in seconds, if available."""
        if value is None:
            return None
        try:
            return max(0, int(value))
        except ValueError:
            try:
                return max(0, parsedate_to_datetime(value).timestamp() - time.time())
            except (ValueError, TypeError, OverflowError, OSError):
                return None

    @staticmethod
    def _remaining_requests(response):
        try:
            return int(response.headers["X-RateLimit-Remaining"])
        except (KeyError, ValueError):
            return None

    def get_requests_remaining(self):
        """Make one request and return its reported remaining quota, if provided."""
        response = self._get_response("https://api.regulations.gov/v4/documents/FDA-2009-N-0501-0012")
        return self._remaining_requests(response)

    def get_request_json(self, endpoint, params=None, print_remaining_requests=False,
                         wait_for_rate_limits=False, skip_duplicates=False):
        """Return API JSON and optionally retry while a short rate-limit wait fits the retry budget.

        Search requests default to the maximum page size unless a size is provided.
        HTTP errors retain their original response, even when the body isn't JSON.
        """
        if endpoint.rstrip("/").rsplit("/", 1)[-1] in ("dockets", "documents", "comments"):
            params = {"page[size]": 250, **(params or {})}
        response = self._get_response(endpoint, params, wait_for_rate_limits, skip_duplicates)
        remaining = self._remaining_requests(response)
        if print_remaining_requests and remaining is not None:
            print(f"(Requests left: {remaining})")
        return response.json()

    def get_items_count(self, data_type, params):
        """Gets the number of items returned by a request in the totalElements attribute.

        Args:
            data_type (str): One of "dockets", "documents", or "comments".
            params (dict): Parameters to specify to the endpoint request for the query. See details
                on available parameters at https://open.gsa.gov/api/regulationsgov/.

        Returns:
            int: Number of items returned by request
        """
        # make sure the data_type is plural
        data_type = data_type if data_type[-1:] == "s" else data_type + "s"

        r_items = self.get_request_json(f'https://api.regulations.gov/v4/{data_type}', params=params)
        totalElements = r_items['meta']['totalElements']
        return totalElements


    def _iter_header_pages(self, data_type, params, max_items=None):
        """Yield unique resources across the API's bounded, inclusive query windows."""
        if max_items is not None and max_items < 0:
            raise ValueError("max_items must be non-negative")
        if max_items == 0:
            return

        base = dict(params)
        if "page[number]" in base and str(base.pop("page[number]")) != "1":
            raise ValueError("Bulk downloads must start on page 1")
        sort_id = "docketId" if data_type == "dockets" else "documentId"
        base["sort"] = f"lastModifiedDate,{sort_id}"
        lower_key = "filter[lastModifiedDate][ge]"
        eastern = tz.gettz("America/New_York")
        lower = base.get(lower_key)
        cursor_utc = None
        seen = set()
        original_total = None
        endpoint = f"https://api.regulations.gov/v4/{data_type}"

        while True:
            page = 1
            window_seen = set()
            while True:
                query = {**base, "page[number]": page}
                if lower is not None:
                    query[lower_key] = lower
                response = self.get_request_json(endpoint, params=query, wait_for_rate_limits=True)
                rows, meta = response["data"], response["meta"]
                total = meta["totalElements"]
                if original_total is None:
                    original_total = total
                if meta.get("pageNumber", page) != page:
                    raise RuntimeError("Incomplete download: requested page did not advance")
                if not rows:
                    if page == 1 and total == 0 and len(seen) >= original_total:
                        return
                    raise RuntimeError("Incomplete download: API returned an unexpected empty page")

                unique = []
                for row in rows:
                    item_id = row["id"]
                    window_seen.add(item_id)
                    if item_id not in seen:
                        seen.add(item_id)
                        unique.append(row)
                        if len(seen) == max_items:
                            yield unique
                            return
                if unique:
                    yield unique

                if meta["lastPage"]:
                    break
                page += 1

            if len(window_seen) >= total:
                if len(seen) < original_total:
                    raise RuntimeError("Incomplete download: unique results fell below the initial total")
                return
            if "filter[lastModifiedDate]" in base:
                raise RuntimeError("Incomplete download: an exact timestamp filter exceeds one query window")
            try:
                timestamp = datetime.fromisoformat(
                    rows[-1]["attributes"]["lastModifiedDate"].replace("Z", "+00:00")
                )
                if timestamp.tzinfo is None:
                    raise ValueError("timestamp has no offset")
            except (AttributeError, KeyError, TypeError, ValueError) as error:
                raise RuntimeError("Incomplete download: invalid API cursor timestamp") from error
            next_utc = timestamp.astimezone(timezone.utc)
            local = next_utc.astimezone(eastern)
            if tz.datetime_ambiguous(local):
                raise RuntimeError("Incomplete download: cursor falls in an ambiguous Eastern hour")
            next_lower = local.strftime("%Y-%m-%d %H:%M:%S")
            if ((cursor_utc is not None and next_utc <= cursor_utc)
                    or (lower is not None and next_lower < lower)
                    or (cursor_utc is not None and next_lower == lower)):
                raise RuntimeError("Incomplete download: timestamp cursor cannot advance")
            cursor_utc, lower = next_utc, next_lower

    def gather_headers(self, data_type, params, db_filename=None, csv_filename=None, max_items=None, verbose=True):
        """Export up to max_items unique search results, or all matches when omitted.

        The bulk paginator uses stable ascending order, inclusive Eastern-time
        cursor filters and the API's own page boundaries. A RuntimeError
        indicates incomplete retrieval. Already written pages are retained.
        """
        if db_filename is None and csv_filename is None:
            raise ValueError("Must specify either a database file name or CSV filename")

        data_type = data_type if data_type.endswith("s") else data_type + "s"
        conn = self._get_database_connection(db_filename) if db_filename is not None else None
        count = 0
        try:
            for page in self._iter_header_pages(data_type, params, max_items):
                data = self._get_processed_data(page, data_type[:-1] + "Id")
                self._output_data(data, data_type + "_header", conn=conn, csv_filename=csv_filename)
                count += len(data)
                if verbose:
                    print(f"{count} unique {data_type} retrieved", flush=True)
            self._remove_duplicates_from_csv(data_type, csv_filename)
        finally:
            self._close_database_connection(conn)
        print(f"Finished: {count} unique {data_type} collected", flush=True)

    def gather_details(self, data_type, ids, db_filename=None, csv_filename=None,
                       insert_every_n_rows=500, skip_duplicates=True, skip_missing=False):
        """Export detail records and return a summary of collected and skipped IDs.

        Bulk callers can opt to skip missing IDs. Other HTTP errors are raised.
        """
        return self._gather_details(
            data_type, ids, db_filename, csv_filename, insert_every_n_rows, skip_duplicates, skip_missing
        )

    def _gather_details(self, data_type, ids, db_filename, csv_filename,
                        insert_every_n_rows=500, skip_duplicates=True, skip_missing=False,
                        relationships=None):
        self._require_output(db_filename, csv_filename)
        if insert_every_n_rows < 1:
            raise ValueError("insert_every_n_rows must be positive")

        data_type = data_type if data_type.endswith("s") else data_type + "s"
        id_col = data_type[:-1] + "Id"
        conn = self._get_database_connection(db_filename) if db_filename is not None else None
        data = []
        includes_attachments = data_type in ("comments", "documents")
        collected, missing, duplicates = [], [], []

        def write_batch():
            self._output_data(data, data_type + "_detail", conn=conn, csv_filename=csv_filename)
            data.clear()

        try:
            for item_id in dict.fromkeys(ids):
                try:
                    result = self.get_request_json(
                        f"https://api.regulations.gov/v4/{data_type}/{item_id}",
                        params={"include": "attachments"} if includes_attachments else None,
                        wait_for_rate_limits=True, skip_duplicates=skip_duplicates,
                    )
                    if skip_duplicates and self._is_duplicated_on_server(result):
                        duplicates.append(item_id)
                        continue
                    resource = result["data"]
                    if resource["id"] != item_id:
                        raise RuntimeError(f"Incomplete download: API returned ID {resource['id']} for {item_id}")
                    resource = self._with_relationships(resource, relationships)
                    attachments = [[
                        attachment for attachment in (result.get("included") or [])
                        if attachment.get("type") == "attachments"
                    ]] if includes_attachments else None
                    processed = self._get_processed_data([resource], id_col, attachments)
                except Exception as error:
                    if (skip_missing and isinstance(error, requests.HTTPError)
                            and error.response is not None and error.response.status_code == 404):
                        missing.append(item_id)
                        continue
                    if data:
                        write_batch()
                    raise
                data.extend(processed)
                collected.append(item_id)
                if len(data) == insert_every_n_rows:
                    write_batch()
            if data:
                write_batch()
        finally:
            self._close_database_connection(conn)

        print(f"Finished: {len(collected)} unique {data_type} collected", flush=True)
        if missing:
            print(f"Incomplete download. Missing detail IDs: {', '.join(missing)}", flush=True)
        if duplicates:
            print(f"Incomplete download. Duplicate IDs on server: {', '.join(duplicates)}", flush=True)
        return DownloadSummary(tuple(collected), tuple(missing), tuple(duplicates))


    @staticmethod
    def _require_output(db_filename, csv_filename):
        if db_filename is None and csv_filename is None:
            raise ValueError("Must specify either a database file name or CSV filename")

    @staticmethod
    def _with_relationships(resource, relationships):
        if not relationships:
            return resource
        attributes = dict(resource["attributes"])
        for key, value in relationships.items():
            if attributes.get(key) in (None, ""):
                attributes[key] = value
        return {**resource, "attributes": attributes}

    def _get_document(self, document_id):
        return self.get_request_json(
            f"https://api.regulations.gov/v4/documents/{document_id}", wait_for_rate_limits=True
        )["data"]

    def _gather_document_comments(self, document, db_filename, csv_filename, seen_ids):
        document_id = document["id"]
        attributes = document["attributes"]
        object_id = attributes.get("objectId")
        if not object_id:
            raise RuntimeError(f"Incomplete download: document {document_id} lacks an internal objectId")
        relationships = {"commentOnDocumentId": document_id, "commentOn": object_id}
        if attributes.get("docketId"):
            relationships["docketId"] = attributes["docketId"]

        ids = []
        conn = self._get_database_connection(db_filename) if db_filename is not None else None
        try:
            for page in self._iter_header_pages("comments", {"filter[commentOnId]": object_id}):
                unique = []
                for resource in page:
                    if resource["id"] not in seen_ids:
                        seen_ids.add(resource["id"])
                        ids.append(resource["id"])
                        unique.append(self._with_relationships(resource, relationships))
                if conn is not None and unique:
                    data = self._get_processed_data(unique, "commentId")
                    self._output_data(data, "comments_header", conn=conn)
        finally:
            self._close_database_connection(conn)

        return self._gather_details(
            "comments", ids, db_filename, csv_filename, skip_missing=True, relationships=relationships
        )

    def gather_comments_by_document(self, document_id, db_filename=None, csv_filename=None):
        """Export publicly retrievable comments for a public document ID."""
        self._require_output(db_filename, csv_filename)
        document = self._get_document(document_id)
        return self._gather_document_comments(document, db_filename, csv_filename, set())

    def gather_comments_by_docket(self, docket_id, db_filename=None, csv_filename=None):
        """Export publicly retrievable comments for the documents in a docket."""
        self._require_output(db_filename, csv_filename)
        parents = []
        conn = self._get_database_connection(db_filename) if db_filename is not None else None
        try:
            for page in self._iter_header_pages("documents", {"filter[docketId]": docket_id}):
                documents = []
                for document in page:
                    if not document["attributes"].get("objectId"):
                        detail = self._get_document(document["id"])
                        document = self._with_relationships(document, {"objectId": detail["attributes"].get("objectId")})
                    document = self._with_relationships(document, {"docketId": docket_id})
                    documents.append(document)
                    parents.append({
                        "id": document["id"],
                        "attributes": {
                            "objectId": document["attributes"].get("objectId"),
                            "docketId": document["attributes"]["docketId"],
                        },
                    })
                if conn is not None:
                    data = self._get_processed_data(documents, "documentId")
                    self._output_data(data, "documents_header", conn=conn)
        finally:
            self._close_database_connection(conn)

        if not parents:
            raise ValueError(f"Docket {docket_id} has no documents")

        seen_ids = set()
        collected, missing, duplicates = [], [], []
        for parent in parents:
            summary = self._gather_document_comments(parent, db_filename, csv_filename, seen_ids)
            collected.extend(summary.collected_ids)
            missing.extend(summary.missing_ids)
            duplicates.extend(summary.duplicate_ids)
        print(f"Docket {docket_id}: collected {len(collected)} unique comments from {len(parents)} documents", flush=True)
        return DownloadSummary(tuple(collected), tuple(missing), tuple(duplicates))


    def get_ids_from_csv(self, csv_filename, data_type, unique=False):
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
        id_column = (data_type[:-1] if data_type[-1:] == "s" else data_type) + "Id"
        ids = []
        with open(csv_filename, encoding="utf8", newline="") as source:
            reader = csv.reader(source)
            columns = self._next_csv_row(reader)
            if columns is not None:
                if id_column not in columns:
                    raise ValueError(f"Missing id column {id_column} in {csv_filename}")
                id_column_index = columns.index(id_column)
                for row in iter(lambda: self._next_csv_row(reader), None):
                    if len(row) != len(columns):
                        raise ValueError(f"Malformed CSV row in {csv_filename}")
                    ids.append(row[id_column_index])

        return list(dict.fromkeys(ids)) if unique else ids

    def _get_database_connection(self, filename, drop_if_exists=False):
        """Open the database and transactionally add any missing export columns."""
        os.makedirs(os.path.dirname(filename) or ".", exist_ok=True)
        conn = sqlite3.connect(filename)
        try:
            with conn:
                conn.execute("BEGIN IMMEDIATE")
                self._create_tables(conn, drop_if_exists)
                for table_name, fields in self._export_schema().items():
                    columns = self._table_fields(conn, table_name)
                    for name, sql_type in fields.items():
                        if name not in columns:
                            conn.execute(f'ALTER TABLE "{table_name}" ADD COLUMN "{name}" {sql_type}')
        except BaseException:
            conn.close()
            raise
        return conn

    def _setup_database(self, filename=None, drop_if_exists=False):
        """Create or migrate the output database and close the connection."""
        if filename is None:
            filename = "regulations.gov_" + datetime.now().strftime("%Y%m%d") + ".db"
        with closing(self._get_database_connection(filename, drop_if_exists)):
            pass

    @staticmethod
    def _create_tables(conn, drop_if_exists=False):
        cur = conn.cursor()
        if drop_if_exists:
            cur.execute('drop table if exists dockets_header')
            cur.execute('drop table if exists dockets_detail')
            cur.execute('drop table if exists documents_header')
            cur.execute('drop table if exists documents_detail')
            cur.execute('drop table if exists comments_header')
            cur.execute('drop table if exists comments_detail')

        cur.execute("""
        CREATE TABLE IF NOT EXISTS dockets_header (
            docketId            TEXT    NOT NULL UNIQUE,
            agencyId            TEXT,
            docketType          TEXT,
            title               TEXT,
            lastModifiedDate    TEXT,
            objectId            TEXT,
            rawAttributes       TEXT,
            sqltime             TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")


        cur.execute("""
        CREATE TABLE IF NOT EXISTS dockets_detail (
            docketId        TEXT    NOT NULL UNIQUE,
            agencyId        TEXT,
            category        TEXT,
            dkAbstract      TEXT,
            docketType      TEXT,
            effectiveDate   TEXT,
            field1          TEXT,
            field2          TEXT,
            generic         TEXT,
            keywords        TEXT,
            legacyId        TEXT,
            modifyDate      TEXT,
            objectId        TEXT,
            organization    TEXT,
            petitionNbr     TEXT,
            program         TEXT,
            rin             TEXT,
            shortTitle      TEXT,
            subType         TEXT,
            subType2        TEXT,
            title           TEXT,
            rawAttributes       TEXT,
            sqltime         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS documents_header (
            documentId          TEXT    NOT NULL UNIQUE,
            agencyId            TEXT,
            allowLateComments   INTEGER,
            openForComment      INTEGER,
            withinCommentPeriod INTEGER,
            commentEndDate      TEXT,
            commentStartDate    TEXT,
            docketId            TEXT,
            documentType        TEXT,
            frDocNum            TEXT,
            lastModifiedDate    TEXT,
            objectId            TEXT,
            postedDate          TEXT,
            subtype             TEXT,
            title               TEXT,
            withdrawn           INTEGER,
            rawAttributes       TEXT,
            sqltime             TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS documents_detail (
            documentId              TEXT    NOT NULL UNIQUE,
            additionalRins          TEXT,
            agencyId                TEXT,
            allowLateComments       INTEGER,
            authorDate              TEXT,
            authors                 TEXT,
            category                TEXT,
            cfrPart                 TEXT,
            city                    TEXT,
            comment                 TEXT,
            commentEndDate          TEXT,
            commentStartDate        TEXT,
            country                 TEXT,
            docAbstract             TEXT,
            docketId                TEXT,
            documentType            TEXT,
            effectiveDate           TEXT,
            exhibitLocation         TEXT,
            exhibitType             TEXT,
            field1                  TEXT,
            field2                  TEXT,
            firstName               TEXT,
            frDocNum                TEXT,
            frVolNum                TEXT,
            govAgency               TEXT,
            govAgencyType           TEXT,
            implementationDate      TEXT,
            lastName                TEXT,
            legacyId                TEXT,
            media                   TEXT,
            modifyDate              TEXT,
            objectId                TEXT,
            ombApproval             TEXT,
            openForComment          INTEGER,
            organization            TEXT,
            originalDocumentId      TEXT,
            pageCount               TEXT,
            paperLength             INTEGER,
            paperWidth              INTEGER,
            postedDate              TEXT,
            postmarkDate            TEXT,
            reasonWithdrawn         TEXT,
            receiveDate             TEXT,
            regWriterInstruction    TEXT,
            restrictReason          TEXT,
            restrictReasonType      TEXT,
            sourceCitation          TEXT,
            startEndPage            TEXT,
            stateProvinceRegion     TEXT,
            subject                 TEXT,
            submitterRep            TEXT,
            submitterRepCityState   TEXT,
            subtype                 TEXT,
            title                   TEXT,
            topics                  TEXT,
            trackingNbr             TEXT,
            withdrawn               INTEGER,
            zip                     TEXT,
            attachmentLinks         TEXT,
            attachments             TEXT,
            rawAttributes       TEXT,
            sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS comments_header (
            commentId               TEXT    NOT NULL UNIQUE,
            agencyId                TEXT,
            docketId                TEXT,
            commentOn               TEXT,
            commentOnDocumentId     TEXT,
            documentType            TEXT,
            lastModifiedDate        TEXT,
            objectId                TEXT,
            postedDate              TEXT,
            title                   TEXT,
            withdrawn               INTEGER,
            rawAttributes       TEXT,
            sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP NOT NULL
        )""")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS comments_detail (
            commentId               TEXT    NOT NULL UNIQUE,
            agencyId                TEXT,
            category                TEXT,
            city                    TEXT,
            comment                 TEXT,
            commentOn               TEXT,
            commentOnDocumentId     TEXT,
            country                 TEXT,
            docAbstract             TEXT,
            docketId                TEXT,
            documentType            TEXT,
            duplicateComments       INTEGER,
            field1                  TEXT,
            field2                  TEXT,
            firstName               TEXT,
            govAgency               TEXT,
            govAgencyType           TEXT,
            lastName                TEXT,
            legacyId                TEXT,
            modifyDate              TEXT,
            objectId                TEXT,
            openForComment          INTEGER,
            organization            TEXT,
            originalDocumentId      TEXT,
            pageCount               TEXT,
            postedDate              TEXT,
            postmarkDate            TEXT,
            reasonWithdrawn         TEXT,
            receiveDate             TEXT,
            restrictReason          TEXT,
            restrictReasonType      TEXT,
            stateProvinceRegion     TEXT,
            submitterRep            TEXT,
            submitterRepCityState   TEXT,
            subtype                 TEXT,
            title                   TEXT,
            trackingNbr             TEXT,
            withdrawn               INTEGER,
            zip                     TEXT,
            attachmentLinks         TEXT,
            attachments             TEXT,
            rawAttributes       TEXT,
            sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")




    @staticmethod
    def _close_database_connection(conn):
        if conn is not None:
            conn.close()

    @staticmethod
    def _table_fields(conn, table_name):
        return {row[1]: row for row in conn.execute(f'PRAGMA table_info("{table_name}")')}

    @classmethod
    @lru_cache(maxsize=1)
    def _export_schema(cls):
        """Use the same column definitions for CSV exports and SQLite migrations."""
        with closing(sqlite3.connect(":memory:")) as template:
            cls._create_tables(template)
            return {
                table_name: {
                    name: column[2] for name, column in cls._table_fields(template, table_name).items()
                    if name != "sqltime"
                }
                for kind in ("dockets", "documents", "comments")
                for table_name in (kind + "_header", kind + "_detail")
            }

    @staticmethod
    def _is_duplicated_on_server(response_json):
        """Recognize the historical duplicate-resource 500 seen in Tests.ipynb."""
        if not isinstance(response_json, dict):
            return False
        errors = response_json.get("errors")
        return isinstance(errors, list) and any(
            isinstance(error, dict)
            and str(error.get("status")) == "500"
            and str(error.get("detail")).startswith("Incorrect result size")
            for error in errors
        )


    def _get_processed_data(self, data, id_col, attachments=None):
        """Used to take the data contained in a response (e.g., the data for a bunch of comments)
        and remove unnecessary columns (i.e., those not specified in `cols`). Also adds the ID
        associated with the items and flattens lists contained in each item's data.

        Args:
            data (list of dict): List of items to process from a request (e.g., a bunch of comments).
                Each dict is expected to be formatted like: {'id': '...', 'attributes': {'attrib1': 'data', ...}, <other keys:values>}
            id_col (str): Name of the ID column for this data type, i.e., 'docketId', 'documentId', or 'commentId'
            attachments (list of lists): Included attachment resources for each detail record.

        Returns:
            list of dict: processed dataset, ready for input into sqlite or output to CSV
        """
        output = []
        for idx, item in enumerate(data):
            attributes = item["attributes"]
            out = {}
            for key, value in attributes.items():
                if key in (id_col, "id", "sqltime", "displayProperties", "highlightedContent", "fileFormats"):
                    continue
                if isinstance(value, list) and all(isinstance(element, str) for element in value):
                    value = " ".join(value)
                elif isinstance(value, (list, dict)):
                    value = json.dumps(value, ensure_ascii=False)
                out[key] = value
            out["rawAttributes"] = json.dumps(attributes, ensure_ascii=False)

            if attachments is not None:
                included = attachments[idx]
                out["attachmentLinks"] = "|".join(
                    file["fileUrl"]
                    for attachment in included
                    for file in (attachment.get("attributes", {}).get("fileFormats") or [])
                    if file.get("fileUrl")
                )
                out["attachments"] = json.dumps(included, ensure_ascii=False)

            # add the item's ID at the first position
            out = {id_col: item['id'], **out}
            output.append(out)

        return output


    def _insert_data(self, data, table_name, conn):
        """Upsert a batch by the public resource ID."""
        fields = self._export_schema()[table_name]
        columns = self._table_fields(conn, table_name)
        identifier = next(iter(fields))
        column_names = ", ".join(f'"{name}"' for name in fields)
        placeholders = ", ".join("?" for _ in fields)
        updates = []
        for name in fields:
            if name == identifier:
                continue
            value = f'excluded."{name}"'
            if table_name.startswith("comments_") and name in _COMMENT_RELATIONSHIPS:
                value = f"""COALESCE(NULLIF({value}, ''), "{table_name}"."{name}")"""
            updates.append(f'"{name}" = {value}')
        params = []
        for record in data:
            # Original databases have NOT NULL constraints on certain dates.
            # Keep their constraints and preserve missing/null values in rawAttributes.
            params.append(tuple(
                "" if record.get(name) is None and columns[name][3] and name != identifier
                else record.get(name)
                for name in fields
            ))
        with conn:
            conn.executemany(
                f'INSERT INTO "{table_name}" ({column_names}) VALUES ({placeholders}) '
                f'ON CONFLICT ("{identifier}") DO UPDATE SET {", ".join(updates)}',
                params,
            )

    @staticmethod
    def _next_csv_row(reader):
        # rawAttributes can combine several individually valid large API fields.
        with _CSV_READ_LOCK:
            previous = csv.field_size_limit()
            csv.field_size_limit(max(previous, 2 ** 31 - 1))
            try:
                return next(reader, None)
            finally:
                csv.field_size_limit(previous)

    def _read_csv_rows(self, csv_filename):
        with open(csv_filename, encoding="utf8", newline="") as source:
            reader = csv.DictReader(source)
            for row in iter(lambda: self._next_csv_row(reader), None):
                if None in row or None in row.values():
                    raise ValueError(f"Malformed CSV row in {csv_filename}")
                yield row

    @staticmethod
    def _replace_csv(csv_filename, columns, rows):
        """Write a complete replacement next to the destination before swapping it in."""
        temp_path = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w", dir=os.path.dirname(csv_filename) or ".", encoding="utf8", newline="", delete=False
            ) as destination:
                temp_path = destination.name
                writer = csv.DictWriter(destination, columns, quoting=csv.QUOTE_ALL, extrasaction="ignore")
                writer.writeheader()
                writer.writerows(rows)
            os.replace(temp_path, csv_filename)
            temp_path = None
        finally:
            if temp_path is not None:
                os.unlink(temp_path)

    def _write_to_csv(self, data, csv_filename, table_name):
        """Append rows under stable columns, extending a valid older header if necessary."""
        columns = list(self._export_schema()[table_name])
        os.makedirs(os.path.dirname(csv_filename) or ".", exist_ok=True)
        existing = None
        if os.path.isfile(csv_filename):
            with open(csv_filename, encoding="utf8", newline="") as source:
                existing = self._next_csv_row(csv.reader(source))
        if existing is None:
            self._replace_csv(csv_filename, columns, data)
            return
        if columns[0] not in existing or len(set(existing)) != len(existing) or "" in existing:
            raise ValueError(f"Invalid CSV header for {table_name} in {csv_filename}")
        expanded = list(dict.fromkeys([*existing, *columns]))
        with open(csv_filename, "rb") as source:
            source.seek(-1, os.SEEK_END)
            ends_with_newline = source.read(1) in (b"\n", b"\r")
        if expanded != existing or not ends_with_newline:
            def rows():
                yield from self._read_csv_rows(csv_filename)
                yield from data

            self._replace_csv(csv_filename, expanded, rows())
            return
        with open(csv_filename, "a", encoding="utf8", newline="") as destination:
            writer = csv.DictWriter(destination, existing, quoting=csv.QUOTE_ALL, extrasaction="ignore")
            writer.writerows(data)

    def _output_data(self, data, table_name, conn=None, csv_filename=None):
        if conn is not None:
            self._insert_data(data, table_name, conn)
        if csv_filename is not None:
            self._write_to_csv(data, csv_filename, table_name)

    def _remove_duplicates_from_csv(self, data_type, csv_filename):
        """Retain the last fetched header for each ID across append runs."""
        if csv_filename is None or not os.path.isfile(csv_filename):
            return
        with open(csv_filename, encoding="utf8", newline="") as source:
            columns = self._next_csv_row(csv.reader(source))
        if columns is None:
            return
        identifier = data_type[:-1] + "Id"
        if identifier not in columns:
            raise ValueError(f"Missing id column {identifier} in {csv_filename}")
        last_row = {}
        relationships = {}
        duplicates = False
        for index, row in enumerate(self._read_csv_rows(csv_filename)):
            item_id = row[identifier]
            if item_id in last_row:
                duplicates = True
            last_row[item_id] = index
            if data_type == "comments":
                populated = {key: row[key] for key in _COMMENT_RELATIONSHIPS if row.get(key)}
                if populated:
                    relationships.setdefault(item_id, {}).update(populated)
        if duplicates:
            def selected():
                for index, row in enumerate(self._read_csv_rows(csv_filename)):
                    item_id = row[identifier]
                    if index == last_row[item_id]:
                        for key, value in relationships.get(item_id, {}).items():
                            if not row.get(key):
                                row[key] = value
                        yield row

            self._replace_csv(csv_filename, columns, selected())


def main(argv=None):
    parser = ArgumentParser(description="Download comments on a given document or docket")
    parser.add_argument("--key", required=True, help="API key from https://open.gsa.gov/api/regulationsgov/")
    target = parser.add_mutually_exclusive_group(required=True)
    target.add_argument("--document", help="Public document ID for which to download comments")
    target.add_argument("--docket", help="Public docket ID for which to download comments")
    args = parser.parse_args(argv)
    downloader = CommentsDownloader(api_key=args.key)
    try:
        if args.docket is not None:
            summary = downloader.gather_comments_by_docket(args.docket, csv_filename=f"{args.docket}.csv")
        else:
            summary = downloader.gather_comments_by_document(args.document, csv_filename=f"{args.document}.csv")
        return 0 if summary.complete else 1
    except (requests.RequestException, RuntimeError, ValueError, OSError, sqlite3.Error) as error:
        print(f"Download failed: {error}", file=sys.stderr)
        if isinstance(error, requests.HTTPError) and error.response is not None and error.response.status_code == 429:
            retry_after = error.response.headers.get("Retry-After")
            if retry_after is not None:
                print(f"Retry-After: {retry_after}", file=sys.stderr)
        return 1
    finally:
        downloader.close()


if __name__ == "__main__":
    sys.exit(main())
