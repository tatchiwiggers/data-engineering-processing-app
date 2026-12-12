-- One row per app per day: price, discount and review count from the Steam store.
with source as (

    select
        app_id,
        fetched_at,
        -- the payload is keyed by the app id as a string: {"544550": {"success": true, "data": {...}}}
        get(payload, app_id::string):data as d
    from {{ source('steam', 'steam_api_responses') }}
    where endpoint = 'app_details'
      and get(payload, app_id::string):success::boolean

)

select
    {{ dbt.hash(dbt.concat(["app_id", "'|'", "fetched_at::date::string"])) }} as store_snapshot_id,
    app_id,
    fetched_at::date                                    as snapshot_date,
    fetched_at,
    d:name::string                                      as app_name,
    d:is_free::boolean                                  as is_free,
    d:price_overview:currency::string                   as currency,
    d:price_overview:initial::number(12, 2) / 100       as list_price,
    d:price_overview:final::number(12, 2) / 100         as sale_price,
    coalesce(d:price_overview:discount_percent::int, 0) as discount_pct,
    d:recommendations:total::int                        as total_recommendations,
    d:achievements:total::int                           as total_achievements,
    array_size(d:dlc)                                   as dlc_count,
    try_to_date(d:release_date:date::string, 'MON DD, YYYY') as release_date,
    d:developers[0]::string                             as developer
from source
qualify row_number() over (
    partition by app_id, fetched_at::date
    order by fetched_at desc
) = 1
