"""Iterate the API's bounded result windows in stable timestamp order."""

from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Protocol
from zoneinfo import ZoneInfo

from ._config import API_BASE, FILTER_TIME_ZONE
from ._errors import PaginationError
from ._http import stable_query_params
from ._models import JSONValue, QueryParams, Resource, ResourceCollection
from ._validation import search_page


class SearchRequest(Protocol):
    def __call__(
        self, endpoint: str, *, params: QueryParams, wait_for_rate_limits: bool
    ) -> JSONValue: ...


def iter_header_pages(
    request: SearchRequest,
    data_type: ResourceCollection,
    params: QueryParams,
    max_items: int | None = None,
) -> Iterator[list[Resource]]:
    """Yield unique resources across the API's bounded, inclusive query windows."""
    base = dict(stable_query_params(params))
    if "page[number]" in base and str(base.pop("page[number]")) != "1":
        raise ValueError("Bulk downloads must start on page 1")
    sort_id = "docketId" if data_type == "dockets" else "documentId"
    base["sort"] = f"lastModifiedDate,{sort_id}"
    lower_key = "filter[lastModifiedDate][ge]"
    eastern = ZoneInfo(FILTER_TIME_ZONE)
    lower = base.get(lower_key)
    cursor_query = lower if isinstance(lower, str) else None
    cursor_utc = None
    seen: set[str] = set()
    original_total = None
    endpoint = f"{API_BASE}/{data_type}"

    while True:
        page = 1
        window_seen: set[str] = set()
        while True:
            query = {**base, "page[number]": page}
            if lower is not None:
                query[lower_key] = lower
            response = request(endpoint, params=query, wait_for_rate_limits=True)
            result = search_page(response, f"{endpoint} page {page}", page)
            rows, total = result["data"], result["total"]
            if original_total is None:
                original_total = total
            if result["page_number"] != page:
                raise PaginationError("Incomplete download: requested page did not advance")
            if not rows:
                if page == 1 and total == 0 and result["last_page"] and len(seen) >= original_total:
                    return
                raise PaginationError("Incomplete download: API returned an unexpected empty page")

            page_ids = {row["id"] for row in rows}
            next_count = len(window_seen) + len(page_ids - window_seen)
            if next_count > total or (next_count == total and not result["last_page"]):
                raise PaginationError(
                    f"Incomplete download: {endpoint} page {page} contradicts totalElements"
                )
            previous_count = len(window_seen)
            window_seen.update(page_ids)
            unique = []
            for row in rows:
                item_id = row["id"]
                if item_id not in seen:
                    seen.add(item_id)
                    unique.append(row)
                    if len(seen) == max_items:
                        yield unique
                        return
            if unique:
                yield unique

            if result["last_page"]:
                break
            if len(window_seen) == previous_count:
                raise PaginationError(
                    f"Incomplete download: {endpoint} page {page} added no new IDs"
                )
            page += 1

        if len(window_seen) >= total:
            if len(seen) < original_total:
                raise PaginationError(
                    "Incomplete download: unique results fell below the initial total"
                )
            return
        if "filter[lastModifiedDate]" in base:
            raise PaginationError(
                "Incomplete download: an exact timestamp filter exceeds one query window"
            )
        try:
            value = rows[-1]["attributes"].get("lastModifiedDate")
            if not isinstance(value, str):
                raise ValueError("timestamp is not a string")
            timestamp = datetime.fromisoformat(value)
            if timestamp.tzinfo is None:
                raise ValueError("timestamp has no offset")
            next_utc = timestamp.astimezone(UTC)
            local = next_utc.astimezone(eastern)
        except (OverflowError, ValueError) as error:
            raise PaginationError("Incomplete download: invalid API cursor timestamp") from error
        if local.utcoffset() != local.replace(fold=1 - local.fold).utcoffset():
            raise PaginationError("Incomplete download: cursor falls in an ambiguous Eastern hour")
        next_lower = local.strftime("%Y-%m-%d %H:%M:%S")
        if (
            (cursor_utc is not None and next_utc <= cursor_utc)
            or (cursor_query is not None and next_lower < cursor_query)
            or (cursor_utc is not None and next_lower == lower)
        ):
            raise PaginationError("Incomplete download: timestamp cursor cannot advance")
        cursor_utc, cursor_query, lower = next_utc, next_lower, next_lower
