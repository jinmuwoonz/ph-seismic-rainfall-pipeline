-- Fails if any recorded earthquake magnitude falls outside realistic seismological bounds (-2.0 to 10.0)
select
    event_id,
    magnitude
from {{ ref('fct_earthquakes') }}
where magnitude is not null
  and (magnitude < -2.0 or magnitude > 10.0)
