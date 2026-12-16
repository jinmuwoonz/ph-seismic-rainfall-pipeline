select
    cast(location_id as varchar(50))      as location_id,
    cast(geoname_id as integer)           as geoname_id,
    cast(city as varchar(100))            as city,
    cast(province as varchar(100))        as province,
    cast(region as varchar(120))          as region,
    cast(area_type as varchar(50))        as area_type,
    cast(latitude as numeric(9, 6))       as latitude,
    cast(longitude as numeric(9, 6))      as longitude,
    cast(population as integer)           as population,
    cast(population_year as integer)      as population_year
from {{ ref('ph_locations') }}
