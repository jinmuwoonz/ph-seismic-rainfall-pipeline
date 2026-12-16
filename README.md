# Philippines Seismic & Rainfall Incremental ELT Pipeline

[![Python](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![PostgreSQL](https://img.shields.io/badge/Supabase_PostgreSQL-17-3ECF8E?style=for-the-badge&logo=supabase&logoColor=white)](https://supabase.com/)
[![dbt Core](https://img.shields.io/badge/dbt_Core-1.9-FF694B?style=for-the-badge&logo=dbt&logoColor=white)](https://docs.getdbt.com/)
[![GitHub Actions](https://img.shields.io/badge/GitHub_Actions-Daily_Cron-2088FF?style=for-the-badge&logo=githubactions&logoColor=white)](.github/workflows/daily_pipeline.yml)
[![Power BI](https://img.shields.io/badge/Power_BI-Desktop-F2C811?style=for-the-badge&logo=powerbi&logoColor=black)](dashboard/POWER_BI_GUIDE.md)

An automated, incremental **ELT data platform** that ingests live **USGS earthquake activity**, **Open-Meteo daily rainfall & wind gusts**, **PSA 2024 Census population**, and **GeoNames Philippines coordinates** into **Supabase PostgreSQL**, transforms and tests them with **dbt Core**, runs daily via **GitHub Actions**, and powers a **Power BI** dashboard answering:

> *"Which Philippine provinces experienced seismic activity alongside heavy or soil-saturating rainfall, and what area-level population was exposed?"*

---

## Dashboard Preview

### Page 1 — Executive Overview (*Compound Seismic & Rainfall Exposure*)
![Executive Overview Dashboard](dashboard/dashboard_page1.png)

### Page 2 — Deep Dive (*Seismic Activity & Provincial Risk Matrix*)
![Seismic Activity & Provincial Risk Matrix](dashboard/dashboard_page2.png)

> **Interactive Report:** [`dashboard/ph_seismic_rainfall_dashboard.pbix`](dashboard/ph_seismic_rainfall_dashboard.pbix) *(Import mode — opens and cross-filters locally without requiring database credentials)* | **Build Guide & DAX:** [`dashboard/POWER_BI_GUIDE.md`](dashboard/POWER_BI_GUIDE.md) | **SQL KPI Reconciliation:** [`sql/02_verify_dashboard_kpis.sql`](sql/02_verify_dashboard_kpis.sql)

---

## Executive Snapshot (`2026-01-01` to `2026-12-15`)

Across **83 Philippine provincial units** (**82 provinces + Metro Manila NCR**, reconciling **100.0%** to the official **112,325,293** PSA 2024 household population) and **28,967 daily province observations**:

* **Seismic Activity (`M4.0+`):** **1,043** total USGS events (`854` within `<= 125 km` of a provincial reference center — `44` `near` + `810` `regional`; `189` distant offshore `> 125 km`), peaking at **M7.8** near **Sarangani** (`2026-06-08`, driving `275` nearby earthquakes in June alone).
* **Heavy Rainfall (`>= 50 mm/day`):** **282** heavy-rainfall province-days capturing full Philippine seasonality — **Amihan** (`65` days in Jan–Feb), **Dry season** (`13` days in Mar–May), and **Habagat / Typhoon season** (`109` days in August alone), led by **Zambales** (`30` days, `3,747.9 mm`), **Occidental Mindoro** (`18` days, `3,082.5 mm`), and **Benguet** (`15` days, `3,869.8 mm` total / `276.4 mm` daily peak / `517.0 mm` 3-day peak).
* **Compound Hazard Days (Nearby Quake `<= 125 km` + Heavy Daily or `>= 100 mm` 3-Day Cumulative Rain):** **11** compound events across **8 provinces** (**Aurora**, **Batanes**, **Davao de Oro**, **Dinagat Islands**, **Occidental Mindoro**, **Surigao del Norte**, **Surigao del Sur**, and **Zambales**), representing **3,822,524** area-level **Unique Exposed Population** (`3.40%` of national population; `104.55M` across `76` provinces experienced at least one individual seismic or heavy-rain hazard day).
* **Data Quality Gate:** **64 / 64** dbt build checks passing (**58 data tests** + **3 source freshness checks**, `0` warnings, `0` errors).

---

## Architecture Diagram

```mermaid
flowchart TD
    USGS["USGS Earthquake API (Philippines BBox)"]
    METEO["Open-Meteo API (Archive + Forecast)"]
    PSA["PSA 2024 Census Excel (1A6DPAG0.xlsx)"]
    GEO["GeoNames PH Gazetteer (PH.zip)"]

    subgraph GHA["Automation: GitHub Actions (Daily 06:00 PHT Cron) or Local CLI"]
        SEED["src/build_locations_seed.py (One-Time Reference Builder)"]
        ING["Python Ingestion (Watermark + 7d Lookback + Retries + Backfill CLI)"]
        DBT["dbt Core (seed -> run -> test -> source freshness)"]
    end

    subgraph SUPA["Supabase PostgreSQL (Session Pooler IPv4)"]
        RAW["raw schema: usgs_earthquakes, open_meteo_weather, pipeline_watermarks"]
        STG["staging schema (views + seed): stg_usgs_earthquakes, stg_open_meteo_weather, ph_locations"]
        MARTS["marts schema (Star Schema): dim_locations, fct_earthquakes, mart_daily_location_hazards"]
    end

    PBI["Power BI Desktop (_Measures DAX + 2-Page Report)"]

    PSA --> SEED
    GEO --> SEED
    SEED -->|"ph_locations.csv (83 units)"| DBT
    USGS --> ING
    METEO --> ING
    ING -->|"Idempotent UPSERT"| RAW
    RAW --> DBT
    DBT --> STG
    STG -->|"Haversine SQL Join + 3-Day Rolling Window"| MARTS
    MARTS --> PBI
```

---

## Data Model (Strict Kimball Star Schema)

Location attributes (`city`, `province`, `region`, `population`) live **only** in `marts.dim_locations` and are intentionally **not** repeated on daily rows in `marts.mart_daily_location_hazards`. This prevents Power BI from double-counting semi-additive `population` across multi-day filters and allows DAX to compute true **Unique Exposed Population** dynamically over any date range.

```mermaid
erDiagram
    dim_locations {
        varchar location_id PK
        integer geoname_id
        varchar city
        varchar province
        varchar region
        varchar area_type
        numeric latitude
        numeric longitude
        integer population
        integer population_year
    }

    fct_earthquakes {
        varchar event_id PK
        timestamp occurred_at_pht
        date event_date_pht
        numeric magnitude
        varchar magnitude_category
        numeric depth_km
        numeric latitude
        numeric longitude
        text place_raw
        varchar status
        varchar nearest_location_id FK
        numeric distance_to_nearest_km
        varchar proximity_band
    }

    mart_daily_location_hazards {
        date hazard_date PK
        varchar location_id PK, FK
        numeric precipitation_mm
        numeric rolling_3d_precipitation_mm
        numeric max_wind_gusts_kmh
        numeric temp_max_c
        numeric temp_min_c
        integer weather_code
        boolean is_heavy_rainfall
        integer quake_count
        numeric max_magnitude
        boolean has_nearby_quake
        boolean is_compound_hazard_day
    }

    dim_locations ||--o{ fct_earthquakes : "nearest province (Haversine)"
    dim_locations ||--o{ mart_daily_location_hazards : "monitored daily"
```

### Layer Breakdown
* **`raw` (Physical Tables):** Idempotent landing tables (`raw.usgs_earthquakes`, `raw.open_meteo_weather`) retaining full `raw_payload JSONB` snapshots alongside typed columns, plus `raw.pipeline_watermarks` tracking Event/Data Time (`last_watermark_utc`) separately from Execution Time (`last_run_at_utc`).
* **`staging` (dbt Views + Seed):** Zero-duplication SQL views (`stg_usgs_earthquakes`, `stg_open_meteo_weather`) standardizing types and converting UTC timestamps to `Asia/Manila`, plus `staging.ph_locations` loaded via `dbt seed`.
* **`marts` (Physical Star Schema Tables):**
  * `marts.dim_locations` — 83 Philippine provincial units with PSA 2024 population and verifiable `geoname_id` lineage.
  * `marts.fct_earthquakes` — Event-level seismic table matched to the nearest provincial unit via pure-SQL Haversine distance + `ROW_NUMBER()`, classified into `near (<25 km)`, `regional (25–125 km)`, and `offshore_far (>125 km)`.
  * `marts.mart_daily_location_hazards` — Unified `(hazard_date, location_id)` daily mart combining daily rainfall, 3-day rolling cumulative precipitation (`ROWS BETWEEN 2 PRECEDING AND CURRENT ROW`), wind gusts, daily nearby quake counts (`<= 125 km`), and compound hazard flags.

---

## Data Sources, Terms & Attribution

| Source | Origin / Endpoint | License & Limits | How Used |
|---|---|---|---|
| **USGS Earthquake API** | `https://earthquake.usgs.gov/fdsnws/event/1/query` (Philippines BBox: `lat 4.5..21.5`, `lon 116.0..127.0`) | Free, Public Domain, No Key. Max `20,000` events/request. | Incremental pulls in 30-day chunks with 7-day revision lookback. |
| **Open-Meteo API** | Historical Archive (`/v1/archive`) & Forecast (`/v1/forecast`) APIs | Free (non-commercial, `< 10,000` calls/day), **CC-BY 4.0** (attribution to [Open-Meteo.com](https://open-meteo.com/)). | Batched 20 provinces/request (`5` calls/chunk), auto-splitting Archive vs. Forecast across the 5-day reanalysis lag. |
| **PSA 2024 Census of Population** | Official PSA table `1A6DPAG0.xlsx` (*Household Population by Region, Province, and HUC: 2024*) | Public Government Data ([psa.gov.ph](https://www.psa.gov.ph)). | Parsed reproducibly into 83 provincial units (`112,325,293` exact national total). |
| **GeoNames Philippines Gazetteer** | `https://download.geonames.org/export/dump/PH.zip` | Free, **CC-BY 4.0** (attribution to [GeoNames.org](https://www.geonames.org/)). | Verifiable WGS84 coordinates looked up by official `geoname_id` (zero hardcoded lat/lon). |

---

## Key Engineering Highlights

1. **Watermark + 7-Day Revision Lookback:** USGS regularly revises magnitudes/depths (`automatic -> reviewed`) days after an event, and Open-Meteo's ERA5 Archive lags by ~5 days. Re-querying a 7-day rolling window with `ON CONFLICT DO UPDATE` captures late revisions and seamlessly upgrades recent `forecast` weather rows to `archive` reanalysis.
2. **Null-Safe Weather Upserts:** `COALESCE()` in `raw.open_meteo_weather`'s `DO UPDATE` guarantees that if Open-Meteo Archive lags by an extra day and returns `NULL`, valid existing `forecast` values are never overwritten with `NULL`.
3. **In-Memory Batch Deduplication:** Deduplicating rows by primary key in Python prior to `psycopg2.extras.execute_values` prevents PostgreSQL's `ON CONFLICT DO UPDATE cannot affect row a second time` error.
4. **Reproducible Reference Seed With Reconciliation:** `src/build_locations_seed.py` strips PSA dot-indentation/footnote markers (`*`, `1/..8/`), rolls up the 17 NCR cities, 17 provincial HUCs, `City of Isabela`, and `BARMM Special Geographic Area` into 83 provincial units, extracts coordinates from `PH.zip`, and asserts `seed_total == 112,325,293` before writing `ph_locations.csv`.
5. **Automated Data Quality Gate (dbt Core):** 58 automated tests (`unique`, `not_null`, `relationships`, `accepted_values`, plus 5 custom singular SQL tests verifying magnitude bounds `-2..10`, PH bounding box coordinates, positive populations, composite grain uniqueness, and non-negative rainfall) + 3 source freshness checks.

---

## Local Setup & Quick Start

### 1. Clone & Create Virtual Environment
```powershell
git clone https://github.com/<your-username>/ph-seismic-rainfall-pipeline.git
cd ph-seismic-rainfall-pipeline

python -m venv .venv
.\.venv\Scripts\pip.exe install --only-binary=:all: -r requirements.txt
```
*(Note: `requirements.txt` pins `dbt-core>=1.9.0,<1.10.0` and `dbt-postgres>=1.9.0,<1.10.0` so prebuilt wheels install cleanly on Windows and Python 3.12/3.13 without source compilation.)*

### 2. Configure Supabase Credentials
1. Copy `.env.example` → `.env` and fill in your **Supabase Session Pooler** (`port 5432`, IPv4-compatible) credentials.
2. Copy `dbt_project/profiles.yml.example` → `dbt_project/profiles.yml` (reads directly from `.env` via `env_var()`—never hardcode passwords).

### 3. Initialize & Run the Full Pipeline
```powershell
# 1. Create raw/staging/marts schemas & base raw tables (idempotent)
.\.venv\Scripts\python.exe -m src.db --init

# 2. (Optional) Regenerate ph_locations.csv from PSA 2024 Excel + GeoNames PH.zip
.\.venv\Scripts\python.exe -m src.build_locations_seed

# 3. Run incremental USGS earthquake & Open-Meteo weather ingestion
.\.venv\Scripts\python.exe -m src.ingest_usgs
.\.venv\Scripts\python.exe -m src.ingest_weather

# 4. Run dbt seed + staging views + marts tables + all 58 tests + freshness
.\.venv\Scripts\python.exe -m src.run_dbt build
.\.venv\Scripts\python.exe -m src.run_dbt source freshness
```

### 4. Enable Free Daily Automation (GitHub Actions)
In your GitHub repo, go to **Settings → Secrets and variables → Actions → New repository secret** and add:
* `SUPABASE_DB_HOST` (your Session Pooler host, e.g. `aws-1-ap-south-1.pooler.supabase.com`)
* `SUPABASE_DB_PORT` (`5432`)
* `SUPABASE_DB_NAME` (`postgres`)
* `SUPABASE_DB_USER` (`postgres.<your-project-ref>`)
* `SUPABASE_DB_PASSWORD` (your Supabase DB password)

The workflow [`.github/workflows/daily_pipeline.yml`](.github/workflows/daily_pipeline.yml) will automatically run every morning at **06:00 AM PHT (`22:00 UTC`)**, and can also be triggered manually via **Actions → Run workflow**.

---

## How to Rerun or Backfill

Both ingestion scripts and all dbt models are **100% idempotent**. Rerunning the same day or overlapping historical windows will never create duplicate rows and will never rewind your daily incremental watermark.

### Safe Incremental Rerun (Local)
Re-runs the last 7-day lookback window from the saved watermark and rebuilds downstream marts:
```powershell
.\.venv\Scripts\python.exe -m src.ingest_usgs
.\.venv\Scripts\python.exe -m src.ingest_weather
.\.venv\Scripts\python.exe -m src.run_dbt run
.\.venv\Scripts\python.exe -m src.run_dbt test
```

### Historical Date-Range Backfill (Local CLI)
Pass explicit `--start-date` and `--end-date` flags (`YYYY-MM-DD`). Both scripts automatically chunk long windows (`30` days for USGS, `60` days × `20` locations for Open-Meteo):
```powershell
.\.venv\Scripts\python.exe -m src.ingest_usgs --start-date 2026-07-01 --end-date 2026-07-31
.\.venv\Scripts\python.exe -m src.ingest_weather --start-date 2026-07-01 --end-date 2026-07-31
.\.venv\Scripts\python.exe -m src.run_dbt run
.\.venv\Scripts\python.exe -m src.run_dbt test
```

### Cloud Backfill via GitHub Actions UI
1. Go to **Actions → Daily Seismic & Rainfall ELT Pipeline → Run workflow**.
2. Enter `start_date` and `end_date` (e.g., `2026-07-01` and `2026-07-31`).
3. Click **Run workflow**.

### Why Backfills Are Safe
* **Zero Duplicates:** Primary keys (`event_id` on `raw.usgs_earthquakes`; `(location_id, weather_date)` on `raw.open_meteo_weather`) enforce `ON CONFLICT DO UPDATE`, backed by `assert_unique_daily_hazard_grain.sql` and dbt `unique` tests.
* **No Watermark Rewind:** `upsert_watermark()` in [`src/db.py`](src/db.py) uses `GREATEST(existing_watermark, new_watermark)`, so backfilling July 2026 when the pipeline is already on December 2026 leaves `last_watermark_utc` at December 2026 while updating `last_run_at_utc` to `NOW()`.
* **Atomic Failure Safety:** Watermarks advance **only** after every API chunk commits cleanly; if chunk 2 of 4 fails, the watermark stays unchanged so the next run cleanly retries.

---

## What Breaks & How I'd Monitor It

| Failure Mode | What Actually Happens | Safeguard Built In | How I'd Monitor / Alert |
|---|---|---|---|
| **USGS or Open-Meteo API downtime / `429` rate limit** | HTTP timeout, `429`, or `5xx` mid-run. | Exponential backoff retries (`HTTP_MAX_RETRIES=3`, honoring `Retry-After`), 20-location batching + `0.5s` pause, and watermark **not** advanced on failure so the next run auto-recovers. | GitHub Actions workflow failure notification (email/Slack webhook) on non-zero exit code. |
| **Open-Meteo Archive lag (> 5 days)** | Archive API returns `NULL` for a recent date before ERA5 reanalysis publishes. | `COALESCE()` in `raw.open_meteo_weather` `DO UPDATE` keeps existing non-null `forecast` values until archive numbers arrive. | Monitor `COUNT(*) FILTER (WHERE precipitation_mm IS NULL)` in `mart_daily_location_hazards` via dbt test/alert. |
| **USGS late magnitude/status revisions** | An `automatic` quake is downgraded/upgraded days later when `reviewed`. | 7-day rolling lookback re-fetches recent events and upserts updated `magnitude`, `depth_km`, `status`, and `updated_at_utc`. | Track `status = 'automatic'` count older than 7 days in `fct_earthquakes`. |
| **Seismically quiet multi-day stretches** | Philippines goes 3–5 days with zero `M4.0+` quakes (observed `Dec 7–11`). | Freshness checks `ingested_at_utc` (refreshed by the 7-day lookback) AND `raw.pipeline_watermarks.last_run_at_utc`—never `occurred_at_utc`—avoiding false alarms. | `dbt source freshness` (`warn > 24h`, `error > 48h`) executed on every daily GitHub Actions run. |
| **Upstream API schema drift / bad values** | Null coordinates, negative rainfall, or out-of-range magnitudes. | Defensive Python parsing logs skipped malformed features, stores full `raw_payload JSONB`, and dbt tests (`assert_valid_magnitude_range`, `assert_valid_ph_coordinates`, `assert_non_negative_precipitation`, `accepted_values`) block silent corruption. | Non-zero exit from `dbt test` fails the GitHub Actions job immediately before BI refresh. |
| **Supabase Free Tier IPv6 / 7-day pause / pooler limits** | Direct IPv6 host fails on GitHub Actions; inactive DB pauses after 7 days; overlapping cron jobs lock DDL. | Uses IPv4 **Session Pooler** (`:5432`); daily cron keeps DB continuously active; GitHub Actions `concurrency` prevents overlapping runs; Power BI uses `Import` mode. | `python -m src.db --init` smoke test runs first in CI; monitor Supabase dashboard connection & storage quotas. |
| **New PSA census / administrative boundary changes** | Future census splits a province or renames a region. | `src/build_locations_seed.py` fails loudly on any unmapped PSA area or any mismatch against the official national total. | Manual PR review + `dbt seed` + `dbt test` whenever reference files change. |

---

## Known Limitations & Design Assumptions

1. **USGS Magnitude Completeness (`~M4.0+`):** USGS's global catalog primarily reports `M >= 4.0` quakes in the Philippines; smaller local tremors (`M1.5–3.9`) tracked by PHIVOLCS are underrepresented.
2. **Nearest-Point Approximation vs. Polygon GIS:** Epicenters are matched to the nearest provincial capital/hub coordinate using Haversine SQL (`<= 125 km` counted as local/regional; `> 125 km` tagged `offshore_far`) rather than PostGIS polygon containment.
3. **Area-Level Population Exposure:** *Unique Exposed Population* reflects total PSA 2024 household population living in a province that crossed a seismic/rainfall threshold—not an exact headcount of displaced or affected residents.
4. **Open-Meteo Grid Resolution & Non-Commercial Tier:** Open-Meteo snaps coordinates to ~9 km reanalysis grid cells and is licensed under CC-BY 4.0 for non-commercial use.

---

## Repository Structure

```text
ph-seismic-rainfall-pipeline/
├── .env.example                       # Supabase Session Pooler environment template
├── .gitignore
├── requirements.txt                   # Pinned Python + dbt-postgres 1.9 dependencies
├── README.md                          # Architecture, data model, backfill runbook & monitoring
├── .github/
│   └── workflows/
│       └── daily_pipeline.yml         # Daily 06:00 PHT cron + manual backfill workflow
├── data/
│   └── reference/
│       ├── 1A6DPAG0.xlsx              # Official PSA 2024 Census of Population
│       └── PH.zip                     # Official GeoNames Philippines gazetteer (CC-BY 4.0)
├── sql/
│   ├── 01_init_raw_schema.sql         # Idempotent DDL for raw/staging/marts + watermarks
│   └── 02_verify_dashboard_kpis.sql   # SQL reconciliation queries for Power BI KPIs
├── src/
│   ├── __init__.py
│   ├── config.py                      # Central config loader & all pipeline constants
│   ├── db.py                          # Supabase connection, schema init & GREATEST() watermarks
│   ├── build_locations_seed.py        # Reproducible PSA 2024 + GeoNames seed builder
│   ├── ingest_usgs.py                 # Incremental + chunked backfill USGS earthquake loader
│   ├── ingest_weather.py              # Incremental + batched Open-Meteo archive/forecast loader
│   └── run_dbt.py                     # .env-aware CLI wrapper for dbt Core
├── dbt_project/
│   ├── dbt_project.yml
│   ├── profiles.yml.example           # Env-var dbt profile template
│   ├── macros/
│   │   └── generate_schema_name.sql   # Exact staging/marts schema naming override
│   ├── seeds/
│   │   ├── ph_locations.csv           # 83 provincial units (112.3M pop + geoname_id)
│   │   └── seeds.yml
│   ├── models/
│   │   ├── staging/
│   │   │   ├── _sources.yml           # Raw source declarations + 24h/48h freshness gates
│   │   │   ├── stg_usgs_earthquakes.sql
│   │   │   ├── stg_open_meteo_weather.sql
│   │   │   └── _staging.yml
│   │   └── marts/
│   │       ├── dim_locations.sql
│   │       ├── fct_earthquakes.sql
│   │       ├── mart_daily_location_hazards.sql
│   │       └── _marts.yml
│   └── tests/
│       ├── assert_positive_population.sql
│       ├── assert_valid_magnitude_range.sql
│       ├── assert_valid_ph_coordinates.sql
│       ├── assert_unique_daily_hazard_grain.sql
│       └── assert_non_negative_precipitation.sql
└── dashboard/
    ├── ph_seismic_rainfall_dashboard.pbix  # Self-contained Power BI Desktop report (Import mode)
    ├── dashboard_page1.png                 # Page 1 Executive Overview preview
    ├── dashboard_page2.png                 # Page 2 Seismic Deep Dive & Risk Matrix preview
    └── POWER_BI_GUIDE.md                   # Step-by-step Supabase connection, DAX & wireframe
```
