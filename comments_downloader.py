import sys
import os
import requests
import sqlite3
import pandas as pd
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from dateutil import tz
import time
import csv
from argparse import ArgumentParser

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

    def __init__(self, api_key):
        self.api_key = api_key
        self._session = requests.Session()

    def close(self):
        """Release pooled HTTP connections."""
        self._session.close()

    def _get_response(self, endpoint, params=None, wait_for_rate_limits=False, skip_duplicates=False):
        timeout = (10, 60)
        attempts = 4
        max_rate_wait = 60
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
                if status == 429 and wait_for_rate_limits:
                    delay = self._retry_delay(response.headers.get("Retry-After"))
                    if delay is not None and rate_waited + delay <= max_rate_wait:
                        time.sleep(delay)
                        rate_waited += delay
                        continue
                elif status in (500, 502, 503, 504):
                    delay = self._retry_delay(response.headers.get("Retry-After"))
                    if delay is None:
                        delay = 2 ** attempt
                    if delay <= max_rate_wait:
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
        if db_filename is None and csv_filename is None:
            raise ValueError("Must specify either a database file name or CSV filename")
        if insert_every_n_rows < 1:
            raise ValueError("insert_every_n_rows must be positive")

        data_type = data_type if data_type.endswith("s") else data_type + "s"
        id_col = data_type[:-1] + "Id"
        conn = self._get_database_connection(db_filename) if db_filename is not None else None
        data, attachments = [], []
        collected, missing, duplicates = [], [], []

        def write_batch():
            processed = self._get_processed_data(data, id_col, attachments if data_type == "comments" else None)
            self._output_data(processed, data_type + "_detail", conn=conn, csv_filename=csv_filename)
            data.clear()
            attachments.clear()

        try:
            for item_id in dict.fromkeys(ids):
                try:
                    result = self.get_request_json(
                        f"https://api.regulations.gov/v4/{data_type}/{item_id}",
                        params={"include": "attachments"} if data_type == "comments" else None,
                        wait_for_rate_limits=True, skip_duplicates=skip_duplicates,
                    )
                except requests.HTTPError as error:
                    if skip_missing and error.response is not None and error.response.status_code == 404:
                        missing.append(item_id)
                        continue
                    raise
                if skip_duplicates and self._is_duplicated_on_server(result):
                    duplicates.append(item_id)
                    continue
                data.append(result["data"])
                included = result.get("included")
                attachments.append(included[0]["attributes"]["fileFormats"] if included else None)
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


    def gather_comments_by_document(self, document_id, db_filename=None, csv_filename=None):
        """User-friendly function for downloading all of the comments on a single document, using
        the documentId visible on the Regulations.gov website. This abstracts away all the details around
        filtering and paginating through the API and downloads the data into either a CSV or sqlite database
        or both.

        Note that if a database is used (i.e., db_filename is not None), the "header" information for comments 
        will be saved, in addition to the "details" of each comment. In other words, the table comments_header 
        will be populated in addition to comments_detail.

        Args:
            document_id (str): document ID, as visible in either the URL or on the website. Note, this is
                distinct from the docket ID and from the API's internal objectId.
            db_filename (str): Name (optionally with path) of the sqlite database to write to. If it doesn't yet exist,
                it will be created automatically. If it does exist, we will add to it. Can be None, in which
                case a CSV should be specified.
            csv_filename (str): Name (optionally with path) of the CSV file to write to. Can be None, in which
                case a database file should be specified.
        """
        if db_filename is None and csv_filename is None:
            raise ValueError("Need to specify either a database filename or CSV filename or both")

        def get_object_id(document_id):
            # first, get the objectId for the document, which we use to filter to its comments
            the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"{the_time}: Getting objectId for document {document_id}...", end="", flush=True)

            r_json = self.get_request_json(f'https://api.regulations.gov/v4/documents/{document_id}')
            object_id = r_json['data']['attributes']['objectId']

            print(f"Got it ({object_id})", flush=True)
            return object_id
        
        def get_comment_ids(object_id):
            # We need to create a temporary CSV so we can read back in the commentIds. This is because the
            # comment headers do not include the associated documentId or objectId, so if we append the 
            # comment headers to an existing file or database, we won't be able to tell which comments
            # correspond to this document.
            the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"{the_time}: Getting comment headers associated with document {document_id}...\n", flush=True)

            temp_filename = f"comment_headers_{datetime.now().strftime('%H%M%S')}.csv"
            self.gather_headers(data_type="comments", 
                                params={'filter[commentOnId]': object_id}, 
                                db_filename=db_filename,
                                csv_filename=temp_filename,
                                verbose=False)
            
            # if file didn't get created, we found 0 comments
            if os.path.isfile(temp_filename):
                comment_ids = self.get_ids_from_csv(temp_filename, "comments", unique=True)

                try:
                    os.remove(temp_filename)
                except:
                    pass
            else:
                return []

            print("\nDone getting comment IDs----------------\n", flush=True)
            return comment_ids

        object_id = get_object_id(document_id)
        comment_ids = get_comment_ids(object_id)

        if len(comment_ids) > 0:
            the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"{the_time}: Getting comments associated with document {document_id}...\n", flush=True)

            self.gather_details("comments", comment_ids, db_filename=db_filename, csv_filename=csv_filename)

            # Get the total number of comments retrieved. This may differ from what we expect if there 
            # are issues during the download process or the database prevents importing duplicates from pagination.
            n_comments = self._get_item_count(data_type="comments", csv_filename=csv_filename, db_filename=db_filename, 
                                              filter_column="commentOnDocumentId", filter_value=document_id)
        else:
            n_comments = 0

        print(f"\nDone getting all {n_comments} comments for document {document_id}----------------\n", flush=True)


    def gather_comments_by_docket(self, docket_id, db_filename=None, csv_filename=None):
        """User-friendly function for downloading all of the comments in a docket, using the docketId visible 
        on the Regulations.gov website. This abstracts away all the details around finding all the documents
        in a given docket and getting their individual comments, including filtering and paginating through 
        the API. It downloads the comments into either a CSV or sqlite database or both.

        Note that if a database is used (i.e., db_filename is not None), the "header" information for documents
        and comments will be saved, in addition to the "details" of each comment. In other words, the table 
        comments_header will be populated in addition to comments_detail, and the table documents_header will
        be populated as well.

        Args:
            document_id (str): document ID, as visible in either the URL or on the website. Note, this is
                distinct from the docket ID and from the API's internal objectId.
            db_filename (str): Name (optionally with path) of the sqlite database to write to. If it doesn't yet exist,
                it will be created automatically. If it does exist, we will add to it. Can be None, in which
                case a CSV should be specified.
            csv_filename (str): Name (optionally with path) of the CSV file to write to. Can be None, in which
                case a database file should be specified.
        """
        if db_filename is None and csv_filename is None:
            raise ValueError("Need to specify either a database filename or CSV filename or both")

        def get_document_ids(docket_id): 
            the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"{the_time}: Getting documents associated with docket {docket_id}...\n", flush=True)
       
            temp_filename = f"document_headers_{datetime.now().strftime('%H%M%S')}.csv"
            self.gather_headers(data_type="documents", 
                                params={'filter[docketId]': docket_id}, 
                                db_filename=db_filename,
                                csv_filename=temp_filename,
                                verbose=False)

            # if file didn't get created, we found 0 documents
            if os.path.isfile(temp_filename):
                document_ids = self.get_ids_from_csv(temp_filename, "documents", unique=True)

                try:
                    os.remove(temp_filename)
                except:
                    pass
            else:
                raise ValueError(f"Docket {docket_id} has no documents (did you specify a documentId instead of a docketId by mistake?)")

            print(f"\nDone----------------\n", flush=True)
            return document_ids

        document_ids = get_document_ids(docket_id)

        for document_id in document_ids:
            the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
            print(f"******************************\n{the_time}: Getting comments for document {document_id}...\n", flush=True)
            self.gather_comments_by_document(document_id, db_filename, csv_filename)

        # get the total number of comments retrieved
        n_comments = self._get_item_count(data_type="comments", csv_filename=csv_filename, db_filename=db_filename, 
                                          filter_column="docketId", filter_value=docket_id)
        print(f"DONE retrieving all {n_comments} comments from {len(document_ids)} document(s) for docket {docket_id}----------------\n", flush=True)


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
        id_column_index = None
        ids = []

        with open(csv_filename, 'r', encoding='utf8', newline='') as f:
            reader = csv.reader(f)
            for row in reader:
                if id_column_index is None:
                    try:
                        id_column_index = row.index(id_column)
                    except ValueError:
                        raise ValueError(f"Missing id column {id_column} in {csv_filename}")
                else:
                    ids.append(row[id_column_index])

        if unique:
            ids = list(set(ids))

        return ids


    def _get_database_connection(self, filename, drop_if_exists=False):
        """Get a connection to the database in the file at filename. If the database does not
        exist it will be created with the necessary tables. If it does exist, tables are kept as-is
        unless drop_if_exists is specified, in which case existing tables are dropped before creating
        the necessary tables.

        Args:
            filename (str): Filename of database, optionally including path.
            drop_if_exists (bool, optional): Whether to drop the necessary tables if they exist.
                Defaults to False, in which case if the tables exist, they will be left as-is and
                new data will be appended.

        Returns:
            sqlite.Connection: open connection to the database
        """
        # If the database exists already, this just ensures all the necessary tables exist
        self._setup_database(filename, drop_if_exists=drop_if_exists)
        return sqlite3.connect(filename)


    def _setup_database(self, filename=None, drop_if_exists=False):
        """Set up a sqlite database with the tables and columns necessary for the data returned
        by the Regulations.gov API.

        Args:
            filename (str): Filename, optionally including path.
            drop_if_exists (bool, optional): Whether to drop the six tables used here if they already exist.
                Defaults to False so that we don't delete any information.
        """
        if filename is None:
            filename = 'regulations.gov_' + datetime.now().strftime('%Y%m%d') + ".db"

        # make the path if necessary
        if len(os.path.dirname(filename)) > 0:
            os.makedirs(os.path.dirname(filename), exist_ok=True)

        conn = sqlite3.connect(filename)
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
            lastModifiedDate    TEXT NOT NULL,
            objectId            TEXT,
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
            modifyDate      TEXT NOT NULL,
            objectId        TEXT,
            organization    TEXT,
            petitionNbr     TEXT,
            program         TEXT,
            rin             TEXT,
            shortTitle      TEXT,
            subType         TEXT,
            subType2        TEXT,
            title           TEXT,
            sqltime         TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS documents_header (
            documentId          TEXT    NOT NULL UNIQUE,
            commentEndDate      TEXT,
            commentStartDate    TEXT,
            docketId            TEXT,
            documentType        TEXT,
            frDocNum            TEXT,
            lastModifiedDate    TEXT NOT NULL,
            objectId            TEXT,
            postedDate          TEXT,
            subtype             TEXT,
            title               TEXT,
            withdrawn           INTEGER,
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
            modifyDate              TEXT NOT NULL,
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
            sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")

        cur.execute("""
        CREATE TABLE IF NOT EXISTS comments_header (
            commentId               TEXT    NOT NULL UNIQUE,
            agencyId                TEXT,
            documentType            TEXT,
            lastModifiedDate        TEXT NOT NULL,
            objectId                TEXT,
            postedDate              TEXT,
            title                   TEXT,
            withdrawn               INTEGER,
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
            modifyDate              TEXT NOT NULL,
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
            sqltime                 TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )""")

        conn.close()


    def _close_database_connection(self, conn):
        """Close a database connection

        Args:
            conn (sqlite3.Connection): Try to close the connection. If there are any errors, ignore them.
        """
        try:
            conn.close()
        except:
            pass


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


    def _get_item_count(self, data_type, csv_filename=None, db_filename=None, filter_column=None, filter_value=None):
        """Simple helper function used to get the number of items retrieved, as stored in either
        a CSV file or a sqlite database.

        Args:
            data_type (str): One of "dockets", "documents", or "comments".
            csv_filename (str): File name (optionally with path) where items are stored. Defaults to 
                None, in which case a db_filename should be specified.
            db_filename (str): File name (optionally with path) where database, containing comments, is located.
                Defaults to None, in which case a csv_filename should be specified.
            filter_column (str): Identifies the column used to filter the database to get the count. Defaults to 
                None for the case when we are using a CSV or don't want to use a filter.
            filter_value (str): The value used in filter_column to filter the database to get the count. Defaults to 
                None for the case when we are using a CSV or don't want to use a filter.

        Returns:
            int: Number of items stored in either the detail table (contained in the database db_filename) or the CSV
        """
        if csv_filename is None and db_filename is None:
            raise ValueError("Must specify either a csv_filename or a db_filename")

        # make sure the data_type is plural
        data_type = data_type if data_type[-1:] == "s" else data_type + "s"

        if db_filename is not None:
            conn = sqlite3.connect(db_filename)
            cur = conn.cursor()
            if filter_column is not None and filter_value is not None:
                n_items = cur.execute(f"select count(*) from {data_type}_detail where {filter_column}=?", (filter_value,)).fetchone()[0]
            else:
                n_items = cur.execute(f"select count(*) from {data_type}_detail").fetchone()[0]

            conn.close()
        else:
            n_items = len(self.get_ids_from_csv(csv_filename, data_type, unique=True))
        
        return n_items


    def _get_processed_data(self, data, id_col, attachments=None):
        """Used to take the data contained in a response (e.g., the data for a bunch of comments)
        and remove unnecessary columns (i.e., those not specified in `cols`). Also adds the ID
        associated with the items and flattens lists contained in each item's data.

        Args:
            data (list of dict): List of items to process from a request (e.g., a bunch of comments).
                Each dict is expected to be formatted like: {'id': '...', 'attributes': {'attrib1': 'data', ...}, <other keys:values>}
            id_col (str): Name of the ID column for this data type, i.e., 'docketId', 'documentId', or 'commentId'
            attachments (list of dict): List of dict with the file attachments, if any. Dict contains 'fileUrl', 'format', and 'size' keys.

        Returns:
            list of dict: processed dataset, ready for input into sqlite or output to CSV
        """
        output = []
        cols = [x for x in data[0]['attributes'].keys() if x not in \
                    ['id', 'displayProperties', 'highlightedContent', 'fileFormats']]

        for idx, item in enumerate(data):
            # get just the dict of columns we want, and if one of the values is a list, flatten it
            out = {k:(' '.join(v) if type(v) == list else v) for (k,v) in item['attributes'].items() if k in cols}

            if attachments is not None:
                if attachments[idx] is not None:
                    # create a "|" separated list of URLs
                    out["attachmentLinks"] = "|".join([x['fileUrl'] for x in attachments[idx]])
                else:
                    out["attachmentLinks"] = ""

            # add the item's ID at the first position
            out = {id_col: item['id'], **out}
            output.append(out)

        return output


    def _insert_data(self, data, table_name, conn, cur=None):
        """Add data to a specified sqlite table

        Args:
            data (list of dict): Data to be inserted into database
            table_name (str): specifies table to insert into (one of: "dockets_header", "dockets_detail",
                "documents_header", "documents_detail", "comments_header", or "comments_detail")
            conn (sqlite3.Connection): Open connection to database
            cur (sqlite3.Cursor): Open cursor into the database
        """
        # upload into staging table, then insert, skipping any rows that violate key constraints
        if conn is None:
            raise ValueError("conn cannot be None")
        if table_name is None:
            raise ValueError("Need to specify table_name")
        if cur is None:
            cur = conn.cursor()

        the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        cols = [x for x in pd.read_sql_query(f'select * from {table_name} limit 1', conn).columns if x != "sqltime"]

        print(f"{the_time}: Inserting {len(data)} records into database...", flush=True)
        pd.DataFrame(data).to_sql("tmp", conn, if_exists="replace", index=False)
        cur.execute(f"INSERT OR IGNORE INTO {table_name} ({','.join(cols)}) SELECT {','.join(cols)} FROM tmp")
        conn.commit()


    def _write_to_csv(self, data, csv_filename):
        """Write out data to a CSV file. Data will be appended to an existing file, or if the file does
        not exist, the file will be created with headers. Subsequent appends do not include the header row.

        Args:
            data (list of dict): Data to write out
            csv_filename (str): Name (optionally with path) of the CSV file to write to
        """
        if csv_filename is None:
            raise ValueError("csv_filename cannot be None")

        the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        print(f"{the_time}: Writing {len(data)} records to {csv_filename}...", end="", flush=True)

        df = pd.DataFrame(data)

        # remove line breaks in each field so that the rows of the CSV correspond to one record
        df.replace(r"\r\n|\n", " ", regex=True, inplace=True)

        # make the path if necessary
        if len(os.path.dirname(csv_filename)) > 0:
            os.makedirs(os.path.dirname(csv_filename), exist_ok=True)

        df.to_csv(csv_filename, index=False, mode='a', quoting=csv.QUOTE_ALL,
                  header=(not os.path.isfile(csv_filename)))

        print("Done", flush=True)


    def _output_data(self, data, table_name=None, conn=None, cur=None, csv_filename=None):
        """Routes the output call to either database or the CSV, depending on parameters

        Args:
            data (list of dict): Data to write out
            table_name (str): For sqlite database, specifies table to insert into (one of: "dockets_header", "dockets_detail",
                "documents_header", "documents_detail", "comments_header", or "comments_detail"). Can be None if using CSV.
            conn (sqlite3.Connection): Open connection to database. Can be None, in which case a CSV should be specified.
                Can be None if using a CSV.
            cur (sqlite3.Cursor): Open cursor into the database. Can be None, in which case a CSV should be specified.
                Can be None if using a CSV.
            csv_filename (str): Name (optionally with path) of the CSV file to write to. Can be None, in which
                case a database file should be specified.
        """
        if conn is None and csv_filename is None:
            raise ValueError("Need to specify either conn or csv_filename")

        if conn is not None:
            self._insert_data(data, table_name, conn, cur)

        if csv_filename is not None:
            self._write_to_csv(data, csv_filename)
    

    def _remove_duplicates_from_csv(self, data_type, csv_filename):
        """Function used to remove duplicates (on docketId, documentId, or commentId, depending on 
        the data_type) from a CSV, which may be introduced because of the pagination mechanism.

        Args:
            data_type (str): One of "dockets", "documents", or "comments".
            csv_filename (str): Name (optionally with path) of the CSV file containing the data. Can be None, in which
                case a database file should be specified.
        """
        if csv_filename is None or not os.path.isfile(csv_filename):
            return

        the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        print(f"{the_time}: Removing any duplicates in the CSV...", flush=True)

        # first, create a tempfile to hold the new CSV
        temp_filename = f"{csv_filename}_temp_{datetime.now().strftime('%H%M%S')}.csv"

        id_column = (data_type[:-1] if data_type[-1:] == "s" else data_type) + "Id"
        id_column_index = None

        ids = set()
        duplicates = 0

        # loop over CSV, adding unique rows to our new CSV
        with open(csv_filename, 'r', encoding='utf8', newline='') as source_file, \
             open(temp_filename, 'w', encoding='utf8', newline='') as dest_file:
            reader = csv.reader(source_file)
            writer = csv.writer(dest_file, quoting=csv.QUOTE_ALL)

            for row in reader:
                if id_column_index is None:
                    try:
                        # get column number of ID column and output header row
                        id_column_index = row.index(id_column)
                        writer.writerow(row)
                    except ValueError:
                        raise ValueError(f"Missing id column {id_column} in {csv_filename}")
                else:
                    new_id = row[id_column_index]
                    if new_id not in ids:  # otherwise, don't add this row to our output file
                        ids.add(new_id)
                        writer.writerow(row)
                    else:
                        duplicates += 1  

        # replace old CSV with new one
        os.remove(csv_filename)
        os.rename(temp_filename, csv_filename)

        the_time = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
        print(f"{the_time}: Done. Removed {duplicates} duplicate rows from {csv_filename}.")


if __name__ == "__main__":
    parser = ArgumentParser(description="Download comments on a given document or docket")
    parser.add_argument("--key", type=str, help="API key used to download the comments. Get one at https://open.gsa.gov/api/regulationsgov/")
    parser.add_argument("--document", type=str, help="documentId for which to download comments")
    parser.add_argument("--docket", type=str, help="docketId for which to download comments")
    args = parser.parse_args()
    api_key = args.key
    if api_key is None:
        # More user-friendly on command-line than raising a ValueError
        print("Error: Must specify an API key (get one at https://open.gsa.gov/api/regulationsgov/)")
    else:
        document_id = args.document
        docket_id = args.docket
        downloader = CommentsDownloader(api_key=api_key)

        if document_id is None and docket_id is None:
            print("Error: Must specify either a docket ID (via --docket) document ID (via --document)")
        elif docket_id is not None:
            print(f"Downloading comments for docket ID {docket_id}...")
            downloader.gather_comments_by_docket(docket_id, csv_filename=f"{docket_id}.csv")
        else:
            print(f"Downloading comments for document ID {document_id}...")
            downloader.gather_comments_by_document(document_id, csv_filename=f"{document_id}.csv")
