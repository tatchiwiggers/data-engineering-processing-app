-- One row per Steam news post. Every daily pull re-fetches the latest 100 posts,
-- so posts are de-duplicated on their id, keeping the most recently fetched version.
with source as (

    select app_id, fetched_at, payload
    from {{ source('steam', 'steam_api_responses') }}
    where endpoint = 'news'

),

posts as (

    select
        source.app_id,
        source.fetched_at,
        item.value as post
    from source,
        lateral flatten(input => source.payload:appnews:newsitems) as item

)

select
    post:gid::string                                        as news_id,
    app_id,
    post:title::string                                      as title,
    post:author::string                                     as author,
    post:url::string                                        as url,
    post:feedname::string                                   as feed_name,
    post:feedlabel::string                                  as feed_label,
    to_timestamp_ntz(post:date::int)                        as published_at,
    coalesce(array_contains('patchnotes'::variant, post:tags), false) as is_patch_notes,
    post:tags                                               as tags,
    post:contents::string                                   as contents,
    fetched_at                                              as last_fetched_at
from posts
qualify row_number() over (partition by news_id order by fetched_at desc) = 1
