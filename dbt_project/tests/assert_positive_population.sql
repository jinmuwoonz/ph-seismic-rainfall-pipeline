-- Fails if any location in dim_locations has a non-positive population count
select
    location_id,
    province,
    population
from {{ ref('dim_locations') }}
where population <= 0
