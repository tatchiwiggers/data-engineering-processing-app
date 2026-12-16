-- Fails if any parsed metric is outside what Steam can physically return.
select 'negative player count' as problem, player_count_id as id
from {{ ref('stg_steam__player_counts') }}
where player_count < 0

union all

select 'unlock pct out of range', achievement_snapshot_id
from {{ ref('stg_steam__achievement_percentages') }}
where unlock_pct not between 0 and 100

union all

select 'discount out of range', store_snapshot_id
from {{ ref('stg_steam__store_snapshots') }}
where discount_pct not between 0 and 100

union all

select 'negative review count', review_month_id
from {{ ref('stg_steam__review_months') }}
where positive_reviews < 0 or negative_reviews < 0
