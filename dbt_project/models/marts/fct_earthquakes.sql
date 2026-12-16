with earthquakes as (
    select *
    from {{ ref('stg_usgs_earthquakes') }}
),

locations as (
    select
        location_id,
        latitude,
        longitude
    from {{ ref('dim_locations') }}
),

-- Compute Haversine great-circle distance (km) from each earthquake epicenter
-- to every monitored Philippine provincial reference point.
scored_distances as (
    select
        e.event_id,
        e.occurred_at_pht,
        e.event_date_pht,
        e.magnitude,
        e.depth_km,
        e.latitude,
        e.longitude,
        e.place_raw,
        e.status,
        l.location_id as nearest_location_id,
        (
            6371.0 * 2.0 * asin(
                sqrt(
                    least(
                        1.0,
                        power(sin(radians(e.latitude - l.latitude) / 2.0), 2)
                        + cos(radians(l.latitude))
                        * cos(radians(e.latitude))
                        * power(sin(radians(e.longitude - l.longitude) / 2.0), 2)
                    )
                )
            )
        ) as distance_km
    from earthquakes e
    cross join locations l
),

nearest_match as (
    select
        *,
        row_number() over (
            partition by event_id
            order by distance_km asc, nearest_location_id asc
        ) as rn
    from scored_distances
)

select
    event_id,
    occurred_at_pht,
    event_date_pht,
    magnitude,
    case
        when magnitude is null then 'Unknown'
        when magnitude < 4.0   then 'Minor (<4.0)'
        when magnitude < 5.0   then 'Light (4.0-4.9)'
        when magnitude < 6.0   then 'Moderate (5.0-5.9)'
        else 'Strong (6.0+)'
    end                                     as magnitude_category,
    depth_km,
    latitude,
    longitude,
    place_raw,
    status,
    nearest_location_id,
    round(distance_km::numeric, 2)          as distance_to_nearest_km,
    case
        when distance_km < 25.0   then 'near'
        when distance_km <= 125.0 then 'regional'
        else 'offshore_far'
    end                                     as proximity_band
from nearest_match
where rn = 1
