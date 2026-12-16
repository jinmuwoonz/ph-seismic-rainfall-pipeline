with source as (
    select *
    from {{ source('raw', 'usgs_earthquakes') }}
),

cleaned as (
    select
        cast(event_id as varchar(64))                                   as event_id,
        occurred_at_utc,
        (occurred_at_utc at time zone 'Asia/Manila')::timestamp         as occurred_at_pht,
        (occurred_at_utc at time zone 'Asia/Manila')::date              as event_date_pht,
        updated_at_utc,
        cast(magnitude as numeric(4, 2))                                as magnitude,
        nullif(trim(mag_type), '')                                      as mag_type,
        cast(depth_km as numeric(6, 2))                                 as depth_km,
        cast(latitude as numeric(9, 6))                                 as latitude,
        cast(longitude as numeric(9, 6))                                as longitude,
        nullif(trim(place), '')                                         as place_raw,
        lower(nullif(trim(status), ''))                                 as status,
        lower(coalesce(nullif(trim(event_type), ''), 'earthquake'))     as event_type,
        coalesce(tsunami, 0)                                            as tsunami_flag,
        sig                                                             as significance_score,
        url                                                             as event_url,
        ingested_at_utc
    from source
    where event_id is not null
      and occurred_at_utc is not null
      and latitude is not null
      and longitude is not null
      and lower(coalesce(event_type, 'earthquake')) = 'earthquake'
)

select *
from cleaned
