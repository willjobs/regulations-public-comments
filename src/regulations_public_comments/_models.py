from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from os import PathLike
from typing import Literal, NotRequired, TypeAlias, TypedDict

FilePath: TypeAlias = str | PathLike[str]
QueryScalar: TypeAlias = str | int | float | bytes
QueryValue: TypeAlias = QueryScalar | Iterable[QueryScalar] | None
QueryParams: TypeAlias = Mapping[str, QueryValue]
RequestParams: TypeAlias = QueryParams | Iterable[tuple[QueryScalar, QueryValue]] | str | bytes
JSONValue: TypeAlias = "str | int | float | bool | None | list[JSONValue] | dict[str, JSONValue]"
ExportRow: TypeAlias = dict[str, str | int | float | bool | None]


ResourceCollection: TypeAlias = Literal["comments", "documents", "dockets"]
ResourceType: TypeAlias = Literal[
    "comment", "comments", "document", "documents", "docket", "dockets"
]

RESOURCE_ID_COLUMNS: Mapping[ResourceCollection, str] = {
    "comments": "commentId",
    "documents": "documentId",
    "dockets": "docketId",
}


def resource_collection(data_type: str) -> ResourceCollection:
    match data_type:
        case "comment" | "comments":
            return "comments"
        case "document" | "documents":
            return "documents"
        case "docket" | "dockets":
            return "dockets"
    raise ValueError(f"Unknown Regulations.gov resource type: {data_type!r}")


@dataclass(frozen=True)
class DownloadSummary:
    """Newly saved resources, unavailable IDs, and IDs reused from SQLite.

    collected_ids lists IDs saved during this run. missing_ids and duplicate_ids
    list IDs skipped because the API reported them as missing or duplicate
    resources. resumed_ids lists IDs reused from the SQLite destination.
    """

    collected_ids: tuple[str, ...]
    missing_ids: tuple[str, ...]
    duplicate_ids: tuple[str, ...]
    resumed_ids: tuple[str, ...] = field(default=(), kw_only=True)

    @property
    def complete(self) -> bool:
        """Whether the download finished without skipping any missing or duplicate IDs."""
        return not (self.missing_ids or self.duplicate_ids)


class PartialDownloadSummary(DownloadSummary):
    """Saved and skipped IDs from an interrupted download."""

    @property
    def complete(self) -> bool:
        return False


class Resource(TypedDict):
    id: str
    attributes: dict[str, JSONValue]


class FileFormat(TypedDict):
    fileUrl: NotRequired[str | None]


class AttachmentAttributes(TypedDict):
    fileFormats: NotRequired[list[FileFormat] | None]


class Attachment(TypedDict):
    attributes: NotRequired[AttachmentAttributes]
