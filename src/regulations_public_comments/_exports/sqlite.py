import sqlite3
from collections.abc import Iterator, Sequence
from contextlib import closing, contextmanager
from pathlib import Path

from .._models import ExportRow, FilePath
from .._schema import TABLE_DEFINITIONS, export_identifier, export_schema, preserved_relationships


def get_database_connection(filename: FilePath) -> sqlite3.Connection:
    """Open the database and transactionally add any missing export columns."""
    Path(filename).parent.mkdir(parents=True, exist_ok=True)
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


def table_fields(conn: sqlite3.Connection, table_name: str) -> dict[str, sqlite3.Row]:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return {row["name"]: row for row in cursor.execute(f'PRAGMA table_info("{table_name}")')}


def insert_data(data: Sequence[ExportRow], table_name: str, conn: sqlite3.Connection) -> None:
    """Upsert a batch by the public resource ID."""
    fields = export_schema()[table_name]
    columns = table_fields(conn, table_name)
    identifier = export_identifier(table_name)
    relationships = preserved_relationships(table_name)
    column_names = ", ".join(f'"{name}"' for name in fields)
    placeholders = ", ".join("?" for _ in fields)
    updates = []
    for name in fields:
        if name == identifier:
            continue
        value = f'excluded."{name}"'
        if name in relationships:
            value = f"""COALESCE(NULLIF({value}, ''), "{table_name}"."{name}")"""
        elif name in ("attachmentLinks", "attachments"):
            value = f'COALESCE({value}, "{table_name}"."{name}")'
        updates.append(f'"{name}" = {value}')
    params = []
    for record in data:
        # Original databases have NOT NULL constraints on certain dates.
        # Keep their constraints and preserve missing/null values in rawAttributes.
        params.append(
            tuple(
                ""
                if record.get(name) is None and columns[name]["notnull"] and name != identifier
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
