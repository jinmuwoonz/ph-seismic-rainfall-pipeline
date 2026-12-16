-- Fails if daily or 3-day rolling precipitation is negative
select
    hazard_date,
    location_id,
    precipitation_mm,
    rolling_3d_precipitation_mm
from {{ ref('mart_daily_location_hazards') }}
where precipitation_mm < 0
   or rolling_3d_precipitation_mm < 0
