-- Monthly review volume and sentiment, with the patches released that month.
-- Answers: does review activity / sentiment move in months the devs ship patches?
with reviews as (

    select * from {{ ref('stg_steam__review_months') }}

),

news as (

    select * from {{ ref('stg_steam__news') }}

),

patches_by_month as (

    select app_id, date_trunc('month', published_at)::date as review_month, count(*) as patches_released
    from news
    where is_patch_notes
    group by 1, 2

),

-- Steam's news API only returns the latest 100 posts, so patch counts are only
-- known from the month of the oldest post we have.
news_coverage as (

    select app_id, date_trunc('month', min(published_at))::date as first_news_month
    from news
    group by 1

)

select
    reviews.review_month_id,
    reviews.app_id,
    reviews.review_month,
    reviews.positive_reviews,
    reviews.negative_reviews,
    reviews.total_reviews,
    round(100 * reviews.positive_reviews / nullif(reviews.total_reviews, 0), 1) as pct_positive,
    -- 3-month window smooths low-volume months (a month with 5 reviews swings wildly).
    round(100 * sum(reviews.positive_reviews) over (partition by reviews.app_id order by reviews.review_month rows between 2 preceding and current row) / nullif(sum(reviews.total_reviews) over (partition by reviews.app_id order by reviews.review_month rows between 2 preceding and current row), 0), 1)
        as pct_positive_3m,
    coalesce(patches.patches_released, 0) as patches_released,
    coalesce(reviews.review_month >= coverage.first_news_month, false) as has_patch_history,
    -- The latest month is still in progress, so its counts are partial.
    reviews.review_month = max(reviews.review_month) over (partition by reviews.app_id) as is_partial_month
from reviews
left join patches_by_month as patches
    on patches.app_id = reviews.app_id and patches.review_month = reviews.review_month
left join news_coverage as coverage
    on coverage.app_id = reviews.app_id
