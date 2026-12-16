"""Land raw Steam API payloads in Snowflake, one row per API call."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

RAW_TABLE = "RAW.STEAM_API_RESPONSES"

CREATE_RAW_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS {RAW_TABLE} (
    endpoint     STRING        NOT NULL COMMENT 'Logical endpoint name, e.g. player_count',
    app_id       NUMBER        NOT NULL COMMENT 'Steam app id',
    request_url  STRING                 COMMENT 'Full URL that was requested',
    payload      VARIANT       NOT NULL COMMENT 'Untouched JSON response body',
    fetched_at   TIMESTAMP_TZ  NOT NULL COMMENT 'When the API was called (UTC)',
    dag_run_id   STRING                 COMMENT 'Airflow run that produced the row',
    loaded_at    TIMESTAMP_TZ  DEFAULT CURRENT_TIMESTAMP()
)
COMMENT = 'Append-only landing table for Steam API responses (Stationeers pipeline)'
"""

# PARSE_JSON isn't allowed inside VALUES, hence INSERT ... SELECT.
INSERT_SQL = f"""
INSERT INTO {RAW_TABLE} (endpoint, app_id, request_url, payload, fetched_at, dag_run_id)
SELECT %(endpoint)s, %(app_id)s, %(request_url)s, PARSE_JSON(%(payload)s),
       %(fetched_at)s::TIMESTAMP_TZ, %(dag_run_id)s
"""


def insert_params(
    *,
    endpoint: str,
    app_id: int,
    request_url: str,
    payload: dict[str, Any],
    fetched_at: datetime,
    dag_run_id: str | None,
) -> dict[str, Any]:
    if fetched_at.tzinfo is None:
        raise ValueError("fetched_at must be timezone-aware")
    return {
        "endpoint": endpoint,
        "app_id": app_id,
        "request_url": request_url,
        "payload": json.dumps(payload, ensure_ascii=False),
        "fetched_at": fetched_at.isoformat(),
        "dag_run_id": dag_run_id,
    }


def load_raw(hook, **row: Any) -> None:
    """Create the landing table if needed and append one response.

    `hook` is an Airflow SnowflakeHook (kept as a parameter so this module stays
    importable and testable without Airflow installed).
    """
    hook.run([CREATE_RAW_TABLE_SQL])
    hook.run(INSERT_SQL, parameters=insert_params(**row))
