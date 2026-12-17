import csv
import json
import os
import sqlite3
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from functools import cache
from threading import Lock
from typing import TypeVar, cast

from ._models import (
    RESOURCE_ID_COLUMNS,
    Attachment,
    ExportRow,
    FilePath,
    Resource,
    ResourceCollection,
)
from ._schema import TABLE_DEFINITIONS

Row = TypeVar("Row")
_CSV_READ_LOCK = Lock()
_COMMENT_RELATIONSHIPS = ("docketId", "commentOn", "commentOnDocumentId")


def get_database_connection(filename: FilePath) -> sqlite3.Connection:
    """Open the database and transactionally add any missing export columns."""
    os.makedirs(os.path.dirname(filename) or ".", exist_ok=True)
    conn = sqlite3.connect(filename)
    try:
        with conn:
            conn.execute("BEGIN IMMEDIATE")
            create_tables(conn)
            for table_name, fields in export_schema().items():
                columns = table_fields(conn, table_name)
                for name, sql_type in fields.items():
                    if name not in columns:
                        conn.execute(f'ALTER TABLE "{table_name}" ADD COLUMN "{name}" {sql_type}')
    except BaseException:
        conn.close()
        raise
    return conn


def create_tables(conn: sqlite3.Connection) -> None:
    for table_name, fields in TABLE_DEFINITIONS.items():
        columns = ", ".join(f'"{name}" {definition}' for name, definition in fields.items())
        conn.execute(f'CREATE TABLE IF NOT EXISTS "{table_name}" ({columns})')


@contextmanager
def database(filename: FilePath | None) -> Iterator[sqlite3.Connection | None]:
    if filename is None:
        yield None
    else:
        with closing(get_database_connection(filename)) as conn:
            yield conn


def table_fields(
    conn: sqlite3.Connection, table_name: str
) -> dict[str, tuple[int, str, str, int, str | None, int]]:
    return {row[1]: row for row in conn.execute(f'PRAGMA table_info("{table_name}")')}


@cache
def export_schema() -> dict[str, dict[str, str]]:
    """Use the same column definitions for CSV exports and SQLite migrations."""
    return {
        table: {
            name: definition.split()[0] for name, definition in fields.items() if name != "sqltime"
        }
        for table, fields in TABLE_DEFINITIONS.items()
    }


def get_processed_data(
    data: Sequence[Resource],
    id_col: str,
    attachments: Sequence[Sequence[Attachment]] | None = None,
) -> list[ExportRow]:
    """Flatten exportable attributes while retaining the original attributes as JSON."""
    output = []
    for idx, item in enumerate(data):
        attributes = item["attributes"]
        out: ExportRow = {}
        for key, value in attributes.items():
            if key in (
                id_col,
                "id",
                "sqltime",
                "displayProperties",
                "highlightedContent",
                "fileFormats",
            ):
                continue
            if isinstance(value, list) and all(isinstance(element, str) for element in value):
                out[key] = " ".join(cast(list[str], value))
            elif isinstance(value, (list, dict)):
                out[key] = json.dumps(value, ensure_ascii=False)
            else:
                out[key] = value
        out["rawAttributes"] = json.dumps(attributes, ensure_ascii=False)

        if attachments is not None:
            included = attachments[idx]
            out["attachmentLinks"] = "|".join(
                url
                for attachment in included
                for file in (attachment.get("attributes", {}).get("fileFormats") or [])
                if (url := file.get("fileUrl"))
            )
            out["attachments"] = json.dumps(included, ensure_ascii=False)

        # add the item's ID at the first position
        out = {id_col: item["id"], **out}
        output.append(out)

    return output


def insert_data(data: Sequence[ExportRow], table_name: str, conn: sqlite3.Connection) -> None:
    """Upsert a batch by the public resource ID."""
    fields = export_schema()[table_name]
    columns = table_fields(conn, table_name)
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
        params.append(
            tuple(
                ""
                if record.get(name) is None and columns[name][3] and name != identifier
                else record.get(name)
                for name in fields
            )
        )
    with conn:
        conn.executemany(
            f'INSERT INTO "{table_name}" ({column_names}) VALUES ({placeholders}) '
            f'ON CONFLICT ("{identifier}") DO UPDATE SET {", ".join(updates)}',
            params,
        )


def next_csv_row(reader: Iterator[Row]) -> Row | None:
    # rawAttributes can combine several individually valid large API fields.
    with _CSV_READ_LOCK:
        previous = csv.field_size_limit()
        csv.field_size_limit(max(previous, 2**31 - 1))
        try:
            return next(reader, None)
        finally:
            csv.field_size_limit(previous)


def read_csv_rows(csv_filename: FilePath) -> Iterator[dict[str, str]]:
    with open(csv_filename, encoding="utf8", newline="") as source:
        reader = csv.DictReader(source, strict=True)
        try:
            for row in iter(lambda: next_csv_row(reader), None):
                if None in row or None in row.values():
                    raise ValueError(f"Malformed CSV row in {csv_filename}")
                yield row
        except csv.Error as error:
            raise ValueError(f"Malformed CSV row in {csv_filename}: {error}") from error


def replace_csv(
    csv_filename: FilePath, columns: Sequence[str], rows: Iterable[Mapping[str, object]]
) -> None:
    """Write a complete replacement next to the destination before swapping it in."""
    temp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=os.path.dirname(csv_filename) or ".",
            encoding="utf8",
            newline="",
            delete=False,
        ) as destination:
            temp_path = destination.name
            writer = csv.DictWriter(
                destination, columns, quoting=csv.QUOTE_ALL, extrasaction="ignore"
            )
            writer.writeheader()
            writer.writerows(rows)
        os.replace(temp_path, csv_filename)
        temp_path = None
    finally:
        if temp_path is not None:
            os.unlink(temp_path)


def write_to_csv(data: Sequence[ExportRow], csv_filename: FilePath, table_name: str) -> None:
    """Append rows under stable columns, extending a valid older header if necessary."""
    columns = list(export_schema()[table_name])
    os.makedirs(os.path.dirname(csv_filename) or ".", exist_ok=True)
    existing = None
    if os.path.isfile(csv_filename):
        with open(csv_filename, encoding="utf8", newline="") as source:
            existing = next_csv_row(csv.reader(source))
    if existing is None:
        replace_csv(csv_filename, columns, data)
        return
    if columns[0] not in existing or len(set(existing)) != len(existing) or "" in existing:
        raise ValueError(f"Invalid CSV header for {table_name} in {csv_filename}")
    if table_name.endswith("_header"):
        data = [{key: row[key] for key in columns if key in row} for row in data]
    expanded = list(dict.fromkeys([*existing, *columns]))
    with open(csv_filename, "rb") as binary_source:
        binary_source.seek(-1, os.SEEK_END)
        ends_with_newline = binary_source.read(1) in (b"\n", b"\r")
        original_size = binary_source.tell()
    if expanded != existing or not ends_with_newline:

        def rows() -> Iterator[Mapping[str, object]]:
            yield from read_csv_rows(csv_filename)
            yield from data

        replace_csv(csv_filename, expanded, rows())
        return
    try:
        with open(csv_filename, "a", encoding="utf8", newline="") as destination:
            writer = csv.DictWriter(
                destination, existing, quoting=csv.QUOTE_ALL, extrasaction="ignore"
            )
            writer.writerows(data)
    except (Exception, KeyboardInterrupt) as error:
        try:
            with open(csv_filename, "r+b") as destination_file:
                destination_file.truncate(original_size)
        except OSError as rollback_error:
            error.add_note(f"Could not roll back the partial CSV append: {rollback_error}")
        raise


def remove_duplicates_from_csv(
    data_type: ResourceCollection, csv_filename: FilePath | None
) -> None:
    """Retain the last fetched header for each ID across append runs."""
    if csv_filename is None or not os.path.isfile(csv_filename):
        return
    with open(csv_filename, encoding="utf8", newline="") as source:
        columns = next_csv_row(csv.reader(source))
    if columns is None:
        return
    identifier = RESOURCE_ID_COLUMNS[data_type]
    if identifier not in columns:
        raise ValueError(f"Missing id column {identifier} in {csv_filename}")
    last_row = {}
    preserved: dict[str, dict[str, str]] = {}
    managed_columns = export_schema()[f"{data_type}_header"]
    preserved_columns = [name for name in columns if name not in managed_columns]
    if data_type == "comments":
        preserved_columns.extend(key for key in _COMMENT_RELATIONSHIPS if key in columns)
    duplicates = False
    for index, row in enumerate(read_csv_rows(csv_filename)):
        item_id = row[identifier]
        if item_id in last_row:
            duplicates = True
        last_row[item_id] = index
        populated = {key: row[key] for key in preserved_columns if row[key]}
        if populated:
            preserved.setdefault(item_id, {}).update(populated)
    if duplicates:

        def selected() -> Iterator[dict[str, str]]:
            for index, row in enumerate(read_csv_rows(csv_filename)):
                item_id = row[identifier]
                if index == last_row[item_id]:
                    for key, value in preserved.get(item_id, {}).items():
                        if not row.get(key):
                            row[key] = value
                    yield row

        replace_csv(csv_filename, columns, selected())
