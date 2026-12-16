-- Fails if any earthquake coordinate falls outside the configured Philippines bounding box
select
    event_id,
    latitude,
    longitude
from {{ ref('fct_earthquakes') }}
where latitude < 4.5
   or latitude > 21.5
   or longitude < 116.0
   or longitude > 127.0
