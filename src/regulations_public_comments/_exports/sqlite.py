from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator, Mapping, Sequence
from contextlib import closing, contextmanager
from dataclasses import dataclass
from pathlib import Path

from .._models import ExportRow, FilePath, JSONValue, ResourceCollection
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
def database(filename: FilePath | None) -> Iterator[SqliteOutput | None]:
    if filename is None:
        yield None
    else:
        with closing(get_database_connection(filename)) as conn:
            yield SqliteOutput(conn)


def table_fields(conn: sqlite3.Connection, table_name: str) -> dict[str, sqlite3.Row]:
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row
    return {row["name"]: row for row in cursor.execute(f'PRAGMA table_info("{table_name}")')}


@dataclass(frozen=True, slots=True)
class _InsertPlan:
    sql: str
    fields: tuple[str, ...]
    required_fields: frozenset[str]


class SqliteOutput:
    """Keep a write plan per table for the lifetime of an export connection."""

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection
        self._plans: dict[str, _InsertPlan] = {}

    def _make_insert_plan(self, table_name: str) -> _InsertPlan:
        fields = tuple(export_schema()[table_name])
        columns = table_fields(self._connection, table_name)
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
        sql = (
            f'INSERT INTO "{table_name}" ({column_names}) VALUES ({placeholders}) '
            f'ON CONFLICT ("{identifier}") DO UPDATE SET {", ".join(updates)}'
        )
        required_fields = frozenset(
            name for name in fields if columns[name]["notnull"] and name != identifier
        )
        return _InsertPlan(sql, fields, required_fields)

    def insert(self, data: Sequence[ExportRow], table_name: str) -> None:
        """Transactionally upsert a batch by public resource ID."""
        plan = self._plans.get(table_name)
        if plan is None:
            plan = self._make_insert_plan(table_name)
            self._plans[table_name] = plan
        # Legacy NOT NULL columns keep their constraints. rawAttributes retains nulls.
        parameters = (
            tuple(
                ""
                if (value := record.get(name)) is None and name in plan.required_fields
                else value
                for name in plan.fields
            )
            for record in data
        )
        with self._connection:
            self._connection.executemany(plan.sql, parameters)

    def has_detail(
        self,
        collection: ResourceCollection,
        item_id: str,
        relationships: Mapping[str, JSONValue] | None,
    ) -> bool:
        """Check that a saved detail row has the expected traversal context."""
        table_name = f"{collection}_detail"
        identifier = export_identifier(table_name)
        filters = {identifier: item_id}
        if relationships:
            for name in preserved_relationships(table_name):
                value = relationships.get(name)
                if isinstance(value, str):
                    filters[name] = value
        conditions = " AND ".join(f'"{name}" = ?' for name in filters)
        row = self._connection.execute(
            f'SELECT "rawAttributes" FROM "{table_name}" WHERE {conditions} LIMIT 1',
            tuple(filters.values()),
        ).fetchone()
        if row is None or not isinstance(row[0], str):
            return False
        # A legacy or placeholder row might contain the ID alone. Require a
        # saved detail representation before counting the row as reusable.
        try:
            return isinstance(json.loads(row[0]), dict)
        except (json.JSONDecodeError, RecursionError):
            return False
