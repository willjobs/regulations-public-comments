import csv
import stat
import tempfile
from collections.abc import Iterable, Iterator, Mapping, Sequence
from os import SEEK_END
from pathlib import Path
from threading import Lock
from typing import TypeVar

from .._models import RESOURCE_ID_COLUMNS, ExportRow, FilePath, ResourceCollection
from .._schema import export_identifier, export_schema, preserved_relationships

Row = TypeVar("Row")
_CSV_READ_LOCK = Lock()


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
    with open(csv_filename, encoding="utf-8-sig", newline="") as source:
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
    path = Path(csv_filename)
    temp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            dir=path.parent,
            encoding="utf8",
            newline="",
            delete=False,
        ) as destination:
            temp_path = Path(destination.name)
            writer = csv.DictWriter(
                destination, columns, quoting=csv.QUOTE_ALL, extrasaction="ignore"
            )
            writer.writeheader()
            writer.writerows(rows)
        if path.exists():
            temp_path.chmod(stat.S_IMODE(path.stat().st_mode))
        temp_path.replace(path)
        temp_path = None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


class CsvOutput:
    """Validate existing content once per download and track subsequent batches."""

    def __init__(self, filename: FilePath, table_name: str) -> None:
        self.path = Path(filename)
        self.table_name = table_name
        self.columns = tuple(export_schema()[table_name])
        self.existing: tuple[str, ...] | None = None
        self.validated = False

    def prepare(self) -> None:
        if self.validated:
            return
        if self.path.exists() and not self.path.is_file():
            raise ValueError(f"CSV destination must be a regular file: {self.path}")
        if self.path.is_file():
            with self.path.open(encoding="utf8", newline="") as source:
                try:
                    header = next_csv_row(csv.reader(source, strict=True))
                except csv.Error as error:
                    raise ValueError(f"Invalid CSV header in {self.path}: {error}") from error
            if header is not None:
                ambiguous_header = self._validate_header(header)
                identifier = export_identifier(self.table_name)
                seen_ids: set[str] = set()
                for row in read_csv_rows(self.path):
                    item_id = row[identifier]
                    if not item_id:
                        raise ValueError(f"Missing {identifier} value in {self.path}")
                    if ambiguous_header:
                        if item_id in seen_ids:
                            raise ValueError(
                                f"Ambiguous CSV export type for {self.table_name} in {self.path}. "
                                "Use a separate destination to preserve duplicate rows."
                            )
                        seen_ids.add(item_id)
                self.existing = tuple(header)
        self.validated = True

    def _validate_header(self, header: Sequence[str]) -> bool:
        identifier = export_identifier(self.table_name)
        columns = set(header)
        if identifier not in columns or len(columns) != len(header) or "" in columns:
            raise ValueError(f"Invalid CSV header for {self.table_name} in {self.path}")
        # A docketId in a document or comment file is a foreign key.
        other_ids = set(RESOURCE_ID_COLUMNS.values()) - set(self.columns)
        if other_ids & columns:
            raise ValueError(f"Incompatible CSV resource type for {self.table_name} in {self.path}")
        collection, _, kind = self.table_name.partition("_")
        sibling = "detail" if kind == "header" else "header"
        expected_columns = set(self.columns)
        sibling_columns = set(export_schema()[f"{collection}_{sibling}"])
        # Legacy files can have a subset of the schema. Columns reserved for the
        # sibling export identify that format unless this file has our full schema.
        if not expected_columns <= columns and (sibling_columns - expected_columns) & columns:
            raise ValueError(f"Incompatible CSV export type for {self.table_name} in {self.path}")
        return (
            kind == "header"
            and not expected_columns <= columns
            and not (expected_columns - sibling_columns) & columns
        )

    def write(self, data: Sequence[ExportRow]) -> None:
        self.prepare()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        existing = self.existing
        if existing is None:
            replace_csv(self.path, self.columns, data)
            self.existing = self.columns
            return
        if self.table_name.endswith("_header"):
            data = [{key: row[key] for key in self.columns if key in row} for row in data]
        expanded = tuple(dict.fromkeys((*existing, *self.columns)))
        with self.path.open("rb") as source:
            source.seek(-1, SEEK_END)
            ends_with_newline = source.read(1) in (b"\n", b"\r")
            original_size = source.tell()
        if expanded != existing or not ends_with_newline:

            def rows() -> Iterator[Mapping[str, object]]:
                yield from read_csv_rows(self.path)
                yield from data

            replace_csv(self.path, expanded, rows())
            self.existing = expanded
            return
        self._append(data, existing, original_size)

    def _append(self, data: Sequence[ExportRow], columns: Sequence[str], size: int) -> None:
        with self.path.open("a", encoding="utf8", newline="") as destination:
            try:
                writer = csv.DictWriter(
                    destination, columns, quoting=csv.QUOTE_ALL, extrasaction="ignore"
                )
                writer.writerows(data)
                destination.flush()
            except (Exception, KeyboardInterrupt) as error:
                try:
                    destination.close()
                except OSError as close_error:
                    error.add_note(
                        f"Could not close the CSV after an append failure: {close_error}"
                    )
                try:
                    with self.path.open("r+b") as rollback:
                        rollback.truncate(size)
                except OSError as rollback_error:
                    error.add_note(f"Could not roll back the partial CSV append: {rollback_error}")
                raise


def remove_duplicates_from_csv(
    data_type: ResourceCollection, csv_filename: FilePath | None
) -> None:
    """Retain the last fetched header for each ID across append runs."""
    if csv_filename is None or not Path(csv_filename).is_file():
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
    preserved_columns.extend(
        key for key in preserved_relationships(f"{data_type}_header") if key in columns
    )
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
