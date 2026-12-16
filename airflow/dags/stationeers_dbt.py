"""Run the dbt-core project whenever the daily Steam snapshot lands.

dbt runs from its own virtualenv baked into the Airflow image (/opt/dbt-venv), against
the project mounted at $DBT_PROJECT_DIR, with the `prod` target.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from airflow.providers.standard.operators.bash import BashOperator
from airflow.sdk import dag

from common.assets import STEAM_DAILY_RAW

DBT = "/opt/dbt-venv/bin/dbt"
DBT_FLAGS = "--project-dir $DBT_PROJECT_DIR --profiles-dir $DBT_PROFILES_DIR --target prod"


@dag(
    dag_id="stationeers_dbt_build",
    description="dbt build (models + tests) for the Stationeers marts in Snowflake",
    # Data-aware scheduling: runs after the daily ingest DAG updates its Asset.
    schedule=[STEAM_DAILY_RAW],
    start_date=datetime(2026, 12, 1, tzinfo=timezone.utc),
    catchup=False,
    max_active_runs=1,
    default_args={"owner": "data", "retries": 1, "retry_delay": timedelta(minutes=10)},
    tags=["stationeers", "dbt"],
)
def stationeers_dbt_build():
    source_freshness = BashOperator(
        task_id="dbt_source_freshness",
        bash_command=f"{DBT} source freshness {DBT_FLAGS}",
    )
    build = BashOperator(
        task_id="dbt_build",
        bash_command=f"{DBT} build {DBT_FLAGS}",
    )
    source_freshness >> build


stationeers_dbt_build()
