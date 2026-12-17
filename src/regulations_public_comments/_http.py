import logging
import time
from collections.abc import Mapping
from email.utils import parsedate_to_datetime
from urllib.parse import urlsplit

import requests

from ._config import (
    API_ORIGIN,
    HTTP_ATTEMPTS,
    HTTP_TIMEOUT,
    RATE_LIMIT_FALLBACK_SECONDS,
    SERVER_RETRY_LIMIT_SECONDS,
)
from ._models import QueryParams, QueryValue, RequestParams

logger = logging.getLogger(__name__)


def _stable_query_value(value: QueryValue) -> QueryValue:
    if value is None or isinstance(value, (str, int, float, bytes)):
        return value
    return tuple(value)


def stable_query_params(params: QueryParams) -> QueryParams:
    """Snapshot iterable parameter values so requests reuse the same filters."""
    return {key: _stable_query_value(value) for key, value in params.items()}


def get_response(
    session: requests.Session,
    api_key: str,
    rate_limit_wait_seconds: float,
    endpoint: str,
    params: RequestParams | None = None,
    wait_for_rate_limits: bool = False,
    skip_duplicates: bool = False,
) -> requests.Response:
    parsed = urlsplit(endpoint)
    if (
        f"{parsed.scheme}://{parsed.netloc.lower()}" not in (API_ORIGIN, f"{API_ORIGIN}:443")
        or "\\" in endpoint
        or any(ord(char) <= 32 or ord(char) == 127 for char in endpoint)
    ):
        raise ValueError(f"Regulations.gov requests require the {API_ORIGIN} HTTPS origin")
    if isinstance(params, Mapping):
        params = stable_query_params(params)
    elif params is not None and not isinstance(params, (str, bytes)):
        params = tuple((key, _stable_query_value(value)) for key, value in params)
    rate_waited: float = 0
    for attempt in range(HTTP_ATTEMPTS):
        try:
            response = session.get(
                endpoint,
                headers={"X-Api-Key": api_key},
                params=params,
                timeout=HTTP_TIMEOUT,
                allow_redirects=False,
            )
        except requests.exceptions.SSLError:
            raise
        except (requests.Timeout, requests.ConnectionError):
            if attempt + 1 == HTTP_ATTEMPTS:
                raise
            logger.debug("Retrying after a connection failure on attempt %d", attempt + 1)
            time.sleep(2**attempt)
            continue

        status = response.status_code
        if 300 <= status < 400:
            raise requests.HTTPError(
                f"Unexpected redirect from Regulations.gov (HTTP {status})", response=response
            )
        if status == 500:
            try:
                duplicate = is_duplicated_on_server(response.json())
            except ValueError:
                duplicate = False
            if duplicate and skip_duplicates:
                return response
            if duplicate:
                response.raise_for_status()

        if attempt + 1 < HTTP_ATTEMPTS:
            if status == 429 and wait_for_rate_limits and rate_limit_wait_seconds:
                delay = _retry_delay(response.headers.get("Retry-After"))
                if delay is None:
                    delay = RATE_LIMIT_FALLBACK_SECONDS
                if rate_waited + delay <= rate_limit_wait_seconds:
                    logger.debug("Retrying HTTP %d in %s seconds", status, delay)
                    time.sleep(delay)
                    rate_waited += delay
                    continue
            elif status in (500, 502, 503, 504):
                delay = _retry_delay(response.headers.get("Retry-After"))
                if delay is None:
                    delay = 2**attempt
                if delay <= SERVER_RETRY_LIMIT_SECONDS:
                    logger.debug("Retrying HTTP %d in %s seconds", status, delay)
                    time.sleep(delay)
                    continue

        response.raise_for_status()
        return response

    raise AssertionError("Request retry loop exhausted")


def _retry_delay(value: str | None) -> float | None:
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


def remaining_requests(response: requests.Response) -> int | None:
    try:
        return int(response.headers["X-RateLimit-Remaining"])
    except (KeyError, ValueError):
        return None


def is_duplicated_on_server(response_json: object) -> bool:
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
