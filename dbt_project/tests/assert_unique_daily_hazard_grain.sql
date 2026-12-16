-- Fails if the composite primary key (hazard_date, location_id) has any duplicate rows
select
    hazard_date,
    location_id,
    count(*) as row_count
from {{ ref('mart_daily_location_hazards') }}
group by 1, 2
having count(*) > 1
