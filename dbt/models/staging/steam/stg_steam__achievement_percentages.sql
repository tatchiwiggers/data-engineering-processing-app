-- One row per achievement per day: % of all owners who have unlocked it.
with source as (

    select app_id, fetched_at, payload
    from {{ source('steam', 'steam_api_responses') }}
    where endpoint = 'achievement_percentages'

),

achievements as (

    select
        source.app_id,
        source.fetched_at,
        item.value:name::string     as achievement_name,
        item.value:percent::float   as unlock_pct  -- Steam sends this as a string, e.g. "26.7"
    from source,
        lateral flatten(input => source.payload:achievementpercentages:achievements) as item

)

select
    {{ dbt.hash(dbt.concat(["app_id", "'|'", "achievement_name", "'|'", "fetched_at::date::string"])) }} as achievement_snapshot_id,
    app_id,
    achievement_name,
    fetched_at::date as snapshot_date,
    unlock_pct,
    fetched_at
from achievements
qualify row_number() over (
    partition by app_id, achievement_name, fetched_at::date
    order by fetched_at desc
) = 1
