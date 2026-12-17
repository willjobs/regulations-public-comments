import json
from collections.abc import Sequence
from typing import cast

from .._models import Attachment, ExportRow, Resource


def normalize_resource(
    item: Resource, id_col: str, attachments: Sequence[Attachment] | None = None
) -> ExportRow:
    """Flatten exportable attributes while retaining the original attributes as JSON."""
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
            "attachmentLinks",
            "attachments",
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
        out["attachmentLinks"] = "|".join(
            url
            for attachment in attachments
            for file in (attachment.get("attributes", {}).get("fileFormats") or [])
            if (url := file.get("fileUrl"))
        )
        out["attachments"] = json.dumps(attachments, ensure_ascii=False)

    return {id_col: item["id"], **out}


def get_processed_data(data: Sequence[Resource], id_col: str) -> list[ExportRow]:
    return [normalize_resource(resource, id_col) for resource in data]
