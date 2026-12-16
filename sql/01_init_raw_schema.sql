-- ============================================================================
-- 01_init_raw_schema.sql
-- Idempotent initialization for ph-seismic-rainfall-pipeline (Supabase Postgres)
-- Safe to run multiple times without dropping or overwriting existing data.
-- ============================================================================

-- Dedicated schemas isolate pipeline tables from Supabase's default `public` schema
CREATE SCHEMA IF NOT EXISTS raw;
CREATE SCHEMA IF NOT EXISTS staging;
CREATE SCHEMA IF NOT EXISTS marts;

-- ----------------------------------------------------------------------------
-- Watermark tracking table for incremental ingestion pipelines
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.pipeline_watermarks (
    pipeline_name       TEXT PRIMARY KEY,
    last_watermark_utc  TIMESTAMPTZ NOT NULL,
    last_run_at_utc     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_run_status     TEXT NOT NULL DEFAULT 'success',
    rows_affected       INTEGER NOT NULL DEFAULT 0,
    notes               TEXT
);

-- ----------------------------------------------------------------------------
-- Raw USGS Earthquakes table (Philippines bounding box)
-- Primary key on event_id enables idempotent UPSERTs on reruns and backfills.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.usgs_earthquakes (
    event_id            TEXT PRIMARY KEY,
    occurred_at_utc     TIMESTAMPTZ NOT NULL,
    updated_at_utc      TIMESTAMPTZ,
    magnitude           DOUBLE PRECISION,
    mag_type            TEXT,
    depth_km            DOUBLE PRECISION,
    latitude            DOUBLE PRECISION NOT NULL,
    longitude           DOUBLE PRECISION NOT NULL,
    place               TEXT,
    status              TEXT,
    event_type          TEXT,
    tsunami             SMALLINT,
    sig                 INTEGER,
    url                 TEXT,
    raw_payload         JSONB NOT NULL,
    ingested_at_utc     TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_raw_usgs_occurred_at
    ON raw.usgs_earthquakes (occurred_at_utc DESC);

CREATE INDEX IF NOT EXISTS idx_raw_usgs_updated_at
    ON raw.usgs_earthquakes (updated_at_utc DESC);

-- ----------------------------------------------------------------------------
-- Raw Open-Meteo Daily Weather table (83 monitored Philippine provincial units)
-- Composite primary key (location_id, weather_date) enables idempotent UPSERTs
-- and seamless forecast -> archive reanalysis upgrades via the 7-day lookback.
-- ----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS raw.open_meteo_weather (
    location_id             TEXT NOT NULL,
    weather_date            DATE NOT NULL,
    precipitation_sum_mm    DOUBLE PRECISION,
    wind_gusts_10m_max_kmh  DOUBLE PRECISION,
    temperature_2m_max_c    DOUBLE PRECISION,
    temperature_2m_min_c    DOUBLE PRECISION,
    weather_code            INTEGER,
    data_source_type        TEXT NOT NULL,
    raw_payload             JSONB NOT NULL,
    ingested_at_utc         TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (location_id, weather_date)
);

CREATE INDEX IF NOT EXISTS idx_raw_weather_date
    ON raw.open_meteo_weather (weather_date DESC);
