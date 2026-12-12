-- One row per app per month: thumbs-up / thumbs-down reviews written that month.
-- Every daily pull re-fetches the full history, so keep the most recent version of each month
-- (the current month keeps growing until it ends).
with source as (

    select app_id, fetched_at, payload
    from {{ source('steam', 'steam_api_responses') }}
    where endpoint = 'review_histogram'
      and payload:results:rollup_type::string = 'month'

),

months as (

    select
        source.app_id,
        source.fetched_at,
        to_timestamp_ntz(item.value:date::int)::date      as review_month,
        item.value:recommendations_up::int                as positive_reviews,
        item.value:recommendations_down::int              as negative_reviews
    from source,
        lateral flatten(input => source.payload:results:rollups) as item

)

select
    {{ dbt.hash(dbt.concat(["app_id", "'|'", "review_month::string"])) }} as review_month_id,
    app_id,
    review_month,
    positive_reviews,
    negative_reviews,
    positive_reviews + negative_reviews as total_reviews,
    fetched_at
from months
qualify row_number() over (partition by app_id, review_month order by fetched_at desc) = 1
