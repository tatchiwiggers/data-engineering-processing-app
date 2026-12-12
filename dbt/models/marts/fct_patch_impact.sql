-- For each patch-notes post: average daily players in the 7 days before vs the 7 days after.
-- Windows exclude the release day itself. Older patches (before ingestion started) will
-- have no player data; the *_days_with_data columns show how much each window is backed by.
with patches as (

    select news_id, app_id, title, url, published_at, published_at::date as release_date
    from {{ ref('stg_steam__news') }}
    where is_patch_notes

),

players as (

    select app_id, activity_date, avg_players
    from {{ ref('fct_daily_players') }}
    where is_complete_day

),

windows as (

    select
        patches.news_id,
        avg(iff(players.activity_date < patches.release_date, players.avg_players, null)) as avg_players_7d_before,
        avg(iff(players.activity_date > patches.release_date, players.avg_players, null)) as avg_players_7d_after,
        count(iff(players.activity_date < patches.release_date, 1, null)) as before_days_with_data,
        count(iff(players.activity_date > patches.release_date, 1, null)) as after_days_with_data
    from patches
    left join players
        on players.app_id = patches.app_id
        and players.activity_date between dateadd('day', -7, patches.release_date)
                                      and dateadd('day', 7, patches.release_date)
        and players.activity_date != patches.release_date
    group by 1

)

select
    patches.news_id,
    patches.app_id,
    patches.title,
    patches.url,
    patches.published_at,
    patches.release_date,
    round(windows.avg_players_7d_before, 1) as avg_players_7d_before,
    round(windows.avg_players_7d_after, 1)  as avg_players_7d_after,
    round(
        100 * (windows.avg_players_7d_after - windows.avg_players_7d_before)
            / nullif(windows.avg_players_7d_before, 0),
        1
    ) as players_change_pct,
    windows.before_days_with_data,
    windows.after_days_with_data,
    -- Only trust the comparison when both windows are mostly covered.
    windows.before_days_with_data >= 5 and windows.after_days_with_data >= 5 as is_comparable
from patches
inner join windows using (news_id)
