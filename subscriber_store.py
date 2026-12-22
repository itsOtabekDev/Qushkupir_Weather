import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


TABLE = "weather_subscribers"


class SubscriberStoreError(Exception):
    def __init__(self, http_status: int | None) -> None:
        self.http_status = http_status


def _request(
    method: str,
    query: dict[str, str],
    payload: dict[str, int | str] | None = None,
) -> object:
    base_url = os.environ.get("SUPABASE_URL", "").rstrip("/")
    service_key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    if not base_url or not service_key:
        raise SubscriberStoreError(None)

    url = f"{base_url}/rest/v1/{TABLE}?{urlencode(query)}"
    headers = {
        "apikey": service_key,
        "Authorization": f"Bearer {service_key}",
        "Accept": "application/json",
    }
    data = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")
    if method == "POST":
        headers["Prefer"] = "resolution=merge-duplicates,return=minimal"

    request = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(request, timeout=10) as response:
            response_body = response.read()
    except HTTPError as error:
        raise SubscriberStoreError(error.code) from None
    except (URLError, TimeoutError):
        raise SubscriberStoreError(None) from None

    if not response_body:
        return None
    return json.loads(response_body.decode("utf-8"))


def subscribe(chat_id: int) -> None:
    _request(
        "POST",
        {"on_conflict": "chat_id"},
        {"chat_id": chat_id},
    )


def update_city(chat_id: int, city: str) -> None:
    _request(
        "PATCH",
        {"chat_id": f"eq.{chat_id}"},
        {"city": city},
    )


def unsubscribe(chat_id: int) -> None:
    _request("DELETE", {"chat_id": f"eq.{chat_id}"})


def list_subscribers() -> list[dict[str, int | str]]:
    subscribers: list[dict[str, int | str]] = []
    offset = 0
    while True:
        data = _request(
            "GET",
            {"select": "chat_id,city", "limit": "1000", "offset": str(offset)},
        )
        if not isinstance(data, list):
            raise SubscriberStoreError(None)
        if any(
            not isinstance(row, dict)
            or not isinstance(row.get("chat_id"), int)
            or not isinstance(row.get("city"), str)
            for row in data
        ):
            raise SubscriberStoreError(None)
        subscribers.extend(data)
        if len(data) < 1000:
            return subscribers
        offset += 1000
