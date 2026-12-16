-- Daily store state: price, sales, and how many new reviews arrived since the last snapshot.
with snapshots as (

    select * from {{ ref('stg_steam__store_snapshots') }}

)

select
    store_snapshot_id,
    app_id,
    app_name,
    snapshot_date,
    currency,
    list_price,
    sale_price,
    discount_pct,
    discount_pct > 0 as is_on_sale,
    total_recommendations,
    total_recommendations
        - lag(total_recommendations) over (partition by app_id order by snapshot_date)
        as new_recommendations,
    datediff(
        'day',
        lag(snapshot_date) over (partition by app_id order by snapshot_date),
        snapshot_date
    ) as days_since_previous_snapshot,
    total_achievements,
    dlc_count
from snapshots
