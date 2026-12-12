"""Ingest Stationeers data from the public Steam APIs into Snowflake RAW.

Two DAGs share one task factory:
  * stationeers_player_count_hourly: concurrent player count, every hour
  * stationeers_steam_daily: store details, news, achievement rates and review history, once a day

Each API call becomes one row in RAW.STEAM_API_RESPONSES with the untouched JSON
payload; dbt does all the parsing.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from airflow.providers.snowflake.hooks.snowflake import SnowflakeHook
from airflow.sdk import Asset, dag, get_current_context, task

from common.assets import STEAM_DAILY_RAW, STEAM_PLAYER_COUNT_RAW
from common.snowflake_raw import load_raw
from common.steam import STATIONEERS_APP_ID, fetch

SNOWFLAKE_CONN_ID = "snowflake_default"

DEFAULT_ARGS = {
    "owner": "data",
    "retries": 3,
    "retry_delay": timedelta(minutes=5),
    "retry_exponential_backoff": True,
}


def make_ingest_task(outlet: Asset | None = None):
    @task(outlets=[outlet] if outlet else [])
    def ingest(endpoint: str) -> dict:
        fetched_at = datetime.now(timezone.utc)
        payload, request_url = fetch(endpoint, STATIONEERS_APP_ID)
        load_raw(
            SnowflakeHook(snowflake_conn_id=SNOWFLAKE_CONN_ID),
            endpoint=endpoint,
            app_id=STATIONEERS_APP_ID,
            request_url=request_url,
            payload=payload,
            fetched_at=fetched_at,
            dag_run_id=get_current_context()["run_id"],
        )
        return {"endpoint": endpoint, "fetched_at": fetched_at.isoformat()}

    return ingest


@dag(
    dag_id="stationeers_player_count_hourly",
    description="Hourly Stationeers concurrent player count from Steam -> Snowflake RAW",
    schedule="@hourly",
    start_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
    catchup=False,  # the API only returns the current value, so backfills are meaningless
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["stationeers", "steam", "ingest"],
)
def player_count_hourly():
    make_ingest_task(STEAM_PLAYER_COUNT_RAW)(endpoint="player_count")


@dag(
    dag_id="stationeers_steam_daily",
    description="Daily Stationeers store details, news, achievements and review history from Steam -> Snowflake RAW",
    schedule="0 6 * * *",
    start_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    default_args=DEFAULT_ARGS,
    tags=["stationeers", "steam", "ingest"],
)
def steam_daily():
    loaded = make_ingest_task().expand(
        endpoint=["app_details", "news", "achievement_percentages", "review_histogram"]
    )

    # Emit one Asset event after all three loads succeed, so dbt runs once per day
    # (outlets on the mapped task would fire once per endpoint).
    @task(outlets=[STEAM_DAILY_RAW])
    def mark_daily_snapshot_loaded(results: list[dict]) -> None:
        print(f"Loaded {len(results)} endpoints: {[r['endpoint'] for r in results]}")

    mark_daily_snapshot_loaded(loaded)


player_count_hourly()
steam_daily()
