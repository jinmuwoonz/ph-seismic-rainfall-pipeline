-- ============================================================================
-- 02_verify_dashboard_kpis.sql
-- Reconciliation queries to cross-check every Power BI KPI card & visual
-- directly against Supabase marts.* tables.
-- ============================================================================

-- 1. Executive Headline KPIs (Full Available Period)
SELECT
    MIN(hazard_date)                                                        AS min_date,
    MAX(hazard_date)                                                        AS max_date,
    COUNT(*)                                                                AS total_location_days,
    SUM(quake_count)                                                        AS total_nearby_quakes_125km,
    MAX(max_magnitude)                                                      AS strongest_nearby_magnitude,
    COUNT(*) FILTER (WHERE is_heavy_rainfall)                               AS heavy_rainfall_province_days,
    COUNT(*) FILTER (WHERE has_nearby_quake)                                AS seismic_province_days,
    COUNT(*) FILTER (WHERE is_compound_hazard_day)                          AS compound_hazard_province_days,
    MAX(precipitation_mm)                                                   AS peak_daily_rainfall_mm,
    MAX(rolling_3d_precipitation_mm)                                        AS peak_3d_rainfall_mm
FROM marts.mart_daily_location_hazards;


-- 2. Unique Exposed Population (Compound Hazard vs. Any Hazard)
-- Counts each affected province's PSA 2024 population ONCE (never multiplied across days).
SELECT
    COUNT(*) FILTER (WHERE has_compound)                                    AS compound_exposed_provinces,
    COALESCE(SUM(population) FILTER (WHERE has_compound), 0)                AS unique_exposed_pop_compound,
    COUNT(*) FILTER (WHERE has_any_hazard)                                  AS any_hazard_exposed_provinces,
    COALESCE(SUM(population) FILTER (WHERE has_any_hazard), 0)              AS unique_exposed_pop_any_hazard,
    SUM(population)                                                         AS total_national_population
FROM (
    SELECT
        l.location_id,
        l.population,
        BOOL_OR(h.is_compound_hazard_day)                                   AS has_compound,
        BOOL_OR(h.is_heavy_rainfall OR h.has_nearby_quake)                  AS has_any_hazard
    FROM marts.dim_locations l
    LEFT JOIN marts.mart_daily_location_hazards h
        ON h.location_id = l.location_id
    GROUP BY l.location_id, l.population
) t;


-- 3. All Compound Hazard Events (Detail Table for Power BI Drill-Down)
SELECT
    h.hazard_date,
    l.province,
    l.region,
    h.quake_count,
    h.max_magnitude,
    h.precipitation_mm,
    h.rolling_3d_precipitation_mm,
    h.max_wind_gusts_kmh,
    l.population
FROM marts.mart_daily_location_hazards h
JOIN marts.dim_locations l
    ON l.location_id = h.location_id
WHERE h.is_compound_hazard_day = TRUE
ORDER BY h.hazard_date DESC, h.max_magnitude DESC;


-- 4. Top 10 Provinces by Nearby Seismic Activity (<= 125 km)
SELECT
    l.province,
    l.region,
    l.population,
    SUM(h.quake_count)                                                      AS total_nearby_quakes,
    MAX(h.max_magnitude)                                                    AS max_magnitude,
    COUNT(*) FILTER (WHERE h.is_heavy_rainfall)                             AS heavy_rain_days,
    COUNT(*) FILTER (WHERE h.is_compound_hazard_day)                        AS compound_days
FROM marts.mart_daily_location_hazards h
JOIN marts.dim_locations l
    ON l.location_id = h.location_id
GROUP BY l.province, l.region, l.population
HAVING SUM(h.quake_count) > 0
ORDER BY total_nearby_quakes DESC, max_magnitude DESC
LIMIT 10;


-- 5. Top 10 Provinces by Heavy Rainfall Days (>= 50 mm/day)
SELECT
    l.province,
    l.region,
    l.population,
    COUNT(*) FILTER (WHERE h.is_heavy_rainfall)                             AS heavy_rain_days,
    ROUND(SUM(h.precipitation_mm), 1)                                       AS total_precip_mm,
    MAX(h.precipitation_mm)                                                 AS max_daily_precip_mm,
    MAX(h.rolling_3d_precipitation_mm)                                      AS max_3d_precip_mm
FROM marts.mart_daily_location_hazards h
JOIN marts.dim_locations l
    ON l.location_id = h.location_id
GROUP BY l.province, l.region, l.population
ORDER BY heavy_rain_days DESC, total_precip_mm DESC
LIMIT 10;


-- 6. Monthly Seismic & Rainfall Trend Summary
SELECT
    DATE_TRUNC('month', hazard_date)::DATE                                  AS month_start,
    SUM(quake_count)                                                        AS nearby_quakes,
    MAX(max_magnitude)                                                      AS max_magnitude,
    COUNT(*) FILTER (WHERE is_heavy_rainfall)                               AS heavy_rain_province_days,
    COUNT(*) FILTER (WHERE is_compound_hazard_day)                          AS compound_hazard_days,
    ROUND(AVG(precipitation_mm), 2)                                         AS avg_daily_precip_mm
FROM marts.mart_daily_location_hazards
GROUP BY 1
ORDER BY 1;


-- 7. Proximity Band Breakdown (All Earthquakes Including Offshore > 125 km)
SELECT
    proximity_band,
    COUNT(*)                                                                AS event_count,
    MIN(magnitude)                                                          AS min_mag,
    MAX(magnitude)                                                          AS max_mag,
    ROUND(AVG(distance_to_nearest_km), 1)                                   AS avg_distance_km
FROM marts.fct_earthquakes
GROUP BY 1
ORDER BY event_count DESC;
