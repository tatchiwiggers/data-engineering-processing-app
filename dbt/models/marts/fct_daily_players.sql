-- Daily player activity rolled up from the hourly samples.
with hourly as (

    select * from {{ ref('stg_steam__player_counts') }}

),

daily as (

    select
        app_id,
        snapshot_hour::date              as activity_date,
        count(*)                         as hours_sampled,
        round(avg(player_count), 1)      as avg_players,
        min(player_count)                as min_players,
        max(player_count)                as peak_players
    from hourly
    group by 1, 2

)

select
    {{ dbt.hash(dbt.concat(["app_id", "'|'", "activity_date::string"])) }} as daily_players_id,
    *,
    -- A day with most hours sampled is safe to compare; partial days (first day, outages) are not.
    hours_sampled >= 20 as is_complete_day,
    round(avg(avg_players) over (
        partition by app_id order by activity_date
        rows between 6 preceding and current row
    ), 1) as avg_players_7d_rolling,
    peak_players - lag(peak_players) over (partition by app_id order by activity_date)
        as peak_players_change
from daily
