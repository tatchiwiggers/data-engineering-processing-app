-- One row per app per hour: the concurrent player count Steam reported.
with source as (

    select * from {{ source('steam', 'steam_api_responses') }}
    where endpoint = 'player_count'
      and payload:response:result::int = 1
      -- Steam sometimes returns 0 for a live game; ingestion now rejects these, this drops old ones.
      and payload:response:player_count::int > 0

)

select
    {{ dbt.hash(dbt.concat(["app_id", "'|'", "date_trunc('hour', fetched_at)::string"])) }} as player_count_id,
    app_id,
    date_trunc('hour', fetched_at)          as snapshot_hour,
    fetched_at,
    payload:response:player_count::int      as player_count,
    dag_run_id
from source
-- Retries and manual re-runs can land more than one sample per hour; keep the latest.
qualify row_number() over (
    partition by app_id, date_trunc('hour', fetched_at)
    order by fetched_at desc
) = 1
