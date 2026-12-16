"""Airflow Assets shared between the ingestion DAGs and the dbt DAG."""

from airflow.sdk import Asset

# Updated whenever the daily Steam snapshot (store details, news, achievements) lands.
STEAM_DAILY_RAW = Asset(name="stationeers_steam_daily_raw")
# Updated by every hourly player-count load.
STEAM_PLAYER_COUNT_RAW = Asset(name="stationeers_steam_player_count_raw")
