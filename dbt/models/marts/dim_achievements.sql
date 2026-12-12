-- Current rarity of every achievement, plus how much its unlock rate moved since we first saw it.
with snapshots as (

    select * from {{ ref('stg_steam__achievement_percentages') }}

),

ranked as (

    select
        *,
        row_number() over (partition by app_id, achievement_name order by snapshot_date desc) as recency_rank,
        first_value(unlock_pct) over (
            partition by app_id, achievement_name order by snapshot_date
        ) as first_seen_unlock_pct,
        min(snapshot_date) over (partition by app_id, achievement_name) as first_seen_date
    from snapshots

)

select
    {{ dbt.hash(dbt.concat(["app_id", "'|'", "achievement_name"])) }} as achievement_id,
    app_id,
    achievement_name,
    -- ACHIEVEMENT_FURNACE_APPRENTICE -> Furnace Apprentice
    initcap(replace(regexp_replace(achievement_name, '^ACHIEVEMENT_', ''), '_', ' ')) as achievement_label,
    unlock_pct,
    case
        when unlock_pct < 5  then 'ultra rare'
        when unlock_pct < 15 then 'rare'
        when unlock_pct < 40 then 'uncommon'
        else 'common'
    end as rarity_tier,
    rank() over (partition by app_id order by unlock_pct asc) as rarity_rank,
    round(unlock_pct - first_seen_unlock_pct, 2) as unlock_pct_change_since_first_seen,
    first_seen_date,
    snapshot_date as last_snapshot_date
from ranked
where recency_rank = 1
