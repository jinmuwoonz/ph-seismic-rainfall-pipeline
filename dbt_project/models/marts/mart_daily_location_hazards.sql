with weather as (
    select
        weather_date                                    as hazard_date,
        location_id,
        precipitation_mm,
        round(
            sum(coalesce(precipitation_mm, 0)) over (
                partition by location_id
                order by weather_date
                rows between 2 preceding and current row
            )::numeric,
            2
        )                                               as rolling_3d_precipitation_mm,
        max_wind_gusts_kmh,
        temp_max_c,
        temp_min_c,
        weather_code,
        (coalesce(precipitation_mm, 0) >= 50.0)         as is_heavy_rainfall
    from {{ ref('stg_open_meteo_weather') }}
),

-- Aggregate earthquakes within <= 125 km ('near' and 'regional') by PHT date and nearest province
daily_earthquakes as (
    select
        event_date_pht                                  as hazard_date,
        nearest_location_id                             as location_id,
        count(*)::integer                               as quake_count,
        max(magnitude)                                  as max_magnitude
    from {{ ref('fct_earthquakes') }}
    where proximity_band in ('near', 'regional')
    group by 1, 2
)

select
    w.hazard_date,
    w.location_id,
    w.precipitation_mm,
    w.rolling_3d_precipitation_mm,
    w.max_wind_gusts_kmh,
    w.temp_max_c,
    w.temp_min_c,
    w.weather_code,
    w.is_heavy_rainfall,
    coalesce(q.quake_count, 0)                          as quake_count,
    q.max_magnitude,
    (coalesce(q.quake_count, 0) >= 1)                   as has_nearby_quake,
    (
        coalesce(q.quake_count, 0) >= 1
        and (
            w.is_heavy_rainfall
            or coalesce(w.rolling_3d_precipitation_mm, 0) >= 100.0
        )
    )                                                   as is_compound_hazard_day
from weather w
left join daily_earthquakes q
    on w.hazard_date = q.hazard_date
   and w.location_id = q.location_id
