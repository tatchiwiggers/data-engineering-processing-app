"""Thin client for the public Steam endpoints this pipeline consumes.

None of these endpoints need an API key. Each fetch returns the raw JSON payload
untouched; all parsing happens downstream in dbt so the raw layer stays replayable.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

STATIONEERS_APP_ID = 544550
TIMEOUT_SECONDS = 30
USER_AGENT = "stationeers-data-pipeline/1.0"


class SteamResponseError(RuntimeError):
    """Steam answered, but not with the payload we expected."""


@dataclass(frozen=True)
class Endpoint:
    name: str
    url: str  # may contain {app_id}
    params: Callable[[int], dict[str, Any]]
    is_valid: Callable[[dict[str, Any], int], bool]


ENDPOINTS: dict[str, Endpoint] = {
    e.name: e
    for e in [
        Endpoint(
            name="player_count",
            url="https://api.steampowered.com/ISteamUserStats/GetNumberOfCurrentPlayers/v1/",
            params=lambda app_id: {"appid": app_id},
            # Steam intermittently answers {"player_count": 0, "result": 1} for live games;
            # treat 0 as a bad response so the task retries instead of storing it.
            is_valid=lambda p, _: p.get("response", {}).get("result") == 1
            and (p["response"].get("player_count") or 0) > 0,
        ),
        Endpoint(
            name="app_details",
            url="https://store.steampowered.com/api/appdetails",
            # cc/l pin the currency (USD) and language so snapshots are comparable over time.
            params=lambda app_id: {"appids": app_id, "cc": "us", "l": "english"},
            is_valid=lambda p, app_id: p.get(str(app_id), {}).get("success") is True,
        ),
        Endpoint(
            name="news",
            url="https://api.steampowered.com/ISteamNews/GetNewsForApp/v2/",
            # maxlength=0 returns full post bodies. 100 posts is ~1 MB, well under VARIANT's 16 MB cap.
            params=lambda app_id: {"appid": app_id, "count": 100, "maxlength": 0},
            is_valid=lambda p, _: isinstance(p.get("appnews", {}).get("newsitems"), list),
        ),
        Endpoint(
            name="achievement_percentages",
            url="https://api.steampowered.com/ISteamUserStats/GetGlobalAchievementPercentagesForApp/v2/",
            params=lambda app_id: {"gameid": app_id},
            is_valid=lambda p, _: isinstance(
                p.get("achievementpercentages", {}).get("achievements"), list
            ),
        ),
        Endpoint(
            # Monthly thumbs-up/down counts since release: the store page's review graph.
            # Undocumented but stable; it gives years of history on the first call.
            name="review_histogram",
            url="https://store.steampowered.com/appreviewhistogram/{app_id}",
            params=lambda app_id: {"l": "english", "review_score_preference": 0},
            is_valid=lambda p, _: isinstance(p.get("results", {}).get("rollups"), list),
        ),
    ]
}


def build_session() -> requests.Session:
    """Session that retries transient failures (429/5xx) with exponential backoff."""
    retry = Retry(
        total=5,
        backoff_factor=2,
        status_forcelist=(429, 500, 502, 503, 504),
        allowed_methods=("GET",),
        respect_retry_after_header=True,
    )
    session = requests.Session()
    session.headers["User-Agent"] = USER_AGENT
    session.mount("https://", HTTPAdapter(max_retries=retry))
    return session


def fetch(
    endpoint_name: str,
    app_id: int = STATIONEERS_APP_ID,
    session: requests.Session | None = None,
) -> tuple[dict[str, Any], str]:
    """Fetch one endpoint. Returns (payload, final request URL)."""
    endpoint = ENDPOINTS[endpoint_name]
    session = session or build_session()

    # Steam's store redirects blocked clients to its homepage instead of returning an error,
    # so treat any redirect as a failure rather than silently parsing HTML.
    response = session.get(
        endpoint.url.format(app_id=app_id),
        params=endpoint.params(app_id),
        timeout=TIMEOUT_SECONDS,
        allow_redirects=False,
    )
    if response.is_redirect:
        raise SteamResponseError(
            f"{endpoint_name}: Steam redirected to {response.headers.get('Location')!r}"
        )
    response.raise_for_status()

    try:
        payload = response.json()
    except ValueError as exc:
        raise SteamResponseError(f"{endpoint_name}: response was not JSON") from exc

    if not endpoint.is_valid(payload, app_id):
        raise SteamResponseError(
            f"{endpoint_name}: unexpected payload shape: {str(payload)[:300]}"
        )
    return payload, response.url
