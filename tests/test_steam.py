"""Unit tests for the Steam client and the raw loader (no network, no Airflow needed)."""

from __future__ import annotations

import json
from datetime import datetime, timezone

import pytest
import requests

from common import snowflake_raw, steam

APP_ID = steam.STATIONEERS_APP_ID

VALID_PAYLOADS = {
    "player_count": {"response": {"player_count": 277, "result": 1}},
    "app_details": {str(APP_ID): {"success": True, "data": {"name": "Stationeers"}}},
    "news": {"appnews": {"appid": APP_ID, "newsitems": [{"gid": "1", "title": "Patch"}]}},
    "achievement_percentages": {
        "achievementpercentages": {"achievements": [{"name": "A", "percent": "26.7"}]}
    },
    "review_histogram": {
        "success": 1,
        "results": {"rollup_type": "month", "rollups": [
            {"date": 1512086400, "recommendations_up": 375, "recommendations_down": 50}
        ]},
    },
}

INVALID_PAYLOADS = {
    "player_count": {"response": {"result": 42}},
    "app_details": {str(APP_ID): {"success": False}},
    "news": {"appnews": {}},
    "achievement_percentages": {},
    "review_histogram": {"success": 1, "results": {}},
}


class FakeResponse:
    def __init__(self, payload=None, status=200, location=None, text=None):
        self._payload = payload
        self.status_code = status
        self.headers = {"Location": location} if location else {}
        self.is_redirect = location is not None
        self.url = "https://example.test/endpoint?appid=544550"
        self._text = text

    def json(self):
        if self._text is not None:
            return json.loads(self._text)
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(f"{self.status_code}")


class FakeSession:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append((url, kwargs))
        return self.response


def test_every_endpoint_has_fixtures():
    assert set(steam.ENDPOINTS) == set(VALID_PAYLOADS) == set(INVALID_PAYLOADS)


@pytest.mark.parametrize("name", sorted(VALID_PAYLOADS))
def test_fetch_returns_payload_and_url(name):
    session = FakeSession(FakeResponse(VALID_PAYLOADS[name]))
    payload, url = steam.fetch(name, APP_ID, session=session)
    assert payload == VALID_PAYLOADS[name]
    assert url.startswith("https://")
    _, kwargs = session.calls[0]
    assert kwargs["allow_redirects"] is False
    assert kwargs["timeout"] == steam.TIMEOUT_SECONDS


@pytest.mark.parametrize("name", sorted(INVALID_PAYLOADS))
def test_fetch_rejects_unexpected_shapes(name):
    session = FakeSession(FakeResponse(INVALID_PAYLOADS[name]))
    with pytest.raises(steam.SteamResponseError, match="unexpected payload"):
        steam.fetch(name, APP_ID, session=session)


def test_fetch_treats_redirect_as_failure():
    session = FakeSession(FakeResponse(status=302, location="https://store.steampowered.com/"))
    with pytest.raises(steam.SteamResponseError, match="redirected"):
        steam.fetch("app_details", APP_ID, session=session)


def test_fetch_rejects_non_json():
    session = FakeSession(FakeResponse(text="<html>nope</html>"))
    with pytest.raises(steam.SteamResponseError, match="not JSON"):
        steam.fetch("news", APP_ID, session=session)


def test_fetch_raises_on_http_error():
    session = FakeSession(FakeResponse(status=503))
    with pytest.raises(requests.HTTPError):
        steam.fetch("player_count", APP_ID, session=session)


def test_zero_player_count_is_rejected():
    # Steam sometimes returns 0 players with result=1; that's a glitch, not real data.
    session = FakeSession(FakeResponse({"response": {"player_count": 0, "result": 1}}))
    with pytest.raises(steam.SteamResponseError):
        steam.fetch("player_count", APP_ID, session=session)


def test_review_histogram_puts_app_id_in_path():
    session = FakeSession(FakeResponse(VALID_PAYLOADS["review_histogram"]))
    steam.fetch("review_histogram", APP_ID, session=session)
    url, _ = session.calls[0]
    assert url.endswith(f"/appreviewhistogram/{APP_ID}")


def test_insert_params_serialises_payload():
    fetched_at = datetime(2026, 12, 12, 10, 0, tzinfo=timezone.utc)
    params = snowflake_raw.insert_params(
        endpoint="news",
        app_id=APP_ID,
        request_url="https://x",
        payload={"title": "Café ☕"},
        fetched_at=fetched_at,
        dag_run_id="manual__1",
    )
    assert json.loads(params["payload"]) == {"title": "Café ☕"}
    assert params["fetched_at"] == "2026-12-12T10:00:00+00:00"


def test_insert_params_requires_timezone():
    with pytest.raises(ValueError):
        snowflake_raw.insert_params(
            endpoint="news",
            app_id=APP_ID,
            request_url="https://x",
            payload={},
            fetched_at=datetime(2026, 12, 12),
            dag_run_id=None,
        )


def test_load_raw_creates_table_then_inserts():
    class FakeHook:
        def __init__(self):
            self.calls = []

        def run(self, sql, parameters=None):
            self.calls.append((sql, parameters))

    hook = FakeHook()
    snowflake_raw.load_raw(
        hook,
        endpoint="player_count",
        app_id=APP_ID,
        request_url="https://x",
        payload=VALID_PAYLOADS["player_count"],
        fetched_at=datetime.now(timezone.utc),
        dag_run_id="r1",
    )
    (create_sql, _), (insert_sql, params) = hook.calls
    assert "CREATE TABLE IF NOT EXISTS" in create_sql[0]
    assert "PARSE_JSON" in insert_sql
    assert params["endpoint"] == "player_count"


@pytest.mark.network
@pytest.mark.parametrize("name", sorted(steam.ENDPOINTS))
def test_live_steam_endpoints(name):
    """Hits the real Steam API. Run with: pytest -m network"""
    payload, _ = steam.fetch(name, APP_ID)
    assert payload
