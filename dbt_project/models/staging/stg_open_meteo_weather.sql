with source as (
    select *
    from {{ source('raw', 'open_meteo_weather') }}
),

cleaned as (
    select
        cast(location_id as varchar(50))                as location_id,
        weather_date,
        cast(precipitation_sum_mm as numeric(6, 2))     as precipitation_mm,
        cast(wind_gusts_10m_max_kmh as numeric(6, 2))   as max_wind_gusts_kmh,
        cast(temperature_2m_max_c as numeric(5, 2))     as temp_max_c,
        cast(temperature_2m_min_c as numeric(5, 2))     as temp_min_c,
        weather_code,
        lower(trim(data_source_type))                   as data_source_type,
        ingested_at_utc
    from source
    where location_id is not null
      and weather_date is not null
)

select *
from cleaned
