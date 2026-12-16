"""Central configuration, environment loader, and project-wide constants."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# ----------------------------------------------------------------------------
# Project Paths
# ----------------------------------------------------------------------------
PROJECT_ROOT = Path(__file__).resolve().parent.parent
SQL_DIR = PROJECT_ROOT / "sql"
DATA_DIR = PROJECT_ROOT / "data"
DBT_PROJECT_DIR = PROJECT_ROOT / "dbt_project"
INIT_RAW_SCHEMA_SQL = SQL_DIR / "01_init_raw_schema.sql"
PSA_POPULATION_XLSX = DATA_DIR / "reference" / "1A6DPAG0.xlsx"
GEONAMES_PH_ZIP = DATA_DIR / "reference" / "PH.zip"
PH_LOCATIONS_SEED_CSV = DBT_PROJECT_DIR / "seeds" / "ph_locations.csv"

# Load local .env if present (in GitHub Actions, environment variables are injected directly)
load_dotenv(PROJECT_ROOT / ".env")


# ----------------------------------------------------------------------------
# Database Configuration (Secrets & Environment Settings from .env)
# ----------------------------------------------------------------------------
@dataclass(frozen=True)
class DatabaseConfig:
    host: str
    port: int
    dbname: str
    user: str
    password: str
    sslmode: str = "require"

    @classmethod
    def from_env(cls) -> "DatabaseConfig":
        required_vars = [
            "SUPABASE_DB_HOST",
            "SUPABASE_DB_PORT",
            "SUPABASE_DB_NAME",
            "SUPABASE_DB_USER",
            "SUPABASE_DB_PASSWORD",
        ]
        missing = [var for var in required_vars if not os.getenv(var)]
        if missing:
            raise ValueError(
                f"Missing required environment variables: {', '.join(missing)}. "
                "Copy .env.example to .env and fill in your Supabase Session Pooler credentials."
            )

        user = os.environ["SUPABASE_DB_USER"].strip()
        password = os.environ["SUPABASE_DB_PASSWORD"].strip()
        if "<your-" in user or "<your-" in password:
            raise ValueError(
                "Placeholder credentials detected in .env. "
                "Replace <your-project-ref> and <your-database-password> with your real Supabase values."
            )

        return cls(
            host=os.environ["SUPABASE_DB_HOST"].strip(),
            port=int(os.environ["SUPABASE_DB_PORT"].strip()),
            dbname=os.environ["SUPABASE_DB_NAME"].strip(),
            user=user,
            password=password,
            sslmode=os.getenv("SUPABASE_DB_SSLMODE", "require").strip(),
        )


DB_CONNECT_TIMEOUT_SECONDS = 15
DB_BATCH_PAGE_SIZE = 500
PIPELINE_SCHEMAS = ("raw", "staging", "marts")


# ----------------------------------------------------------------------------
# Shared HTTP & Retry Settings
# ----------------------------------------------------------------------------
HTTP_USER_AGENT = "ph-seismic-rainfall-pipeline/1.0"
HTTP_TIMEOUT_SECONDS = int(os.getenv("HTTP_TIMEOUT_SECONDS", "30"))
HTTP_MAX_RETRIES = int(os.getenv("HTTP_MAX_RETRIES", "3"))
HTTP_BACKOFF_FACTOR = 1.5
HTTP_RETRY_STATUS_CODES = (429, 500, 502, 503, 504)


# ----------------------------------------------------------------------------
# USGS Earthquake Pipeline Constants
# ----------------------------------------------------------------------------
USGS_PIPELINE_NAME = "usgs_earthquakes"
USGS_API_URL = "https://earthquake.usgs.gov/fdsnws/event/1/query"
USGS_LOOKBACK_DAYS = int(os.getenv("USGS_LOOKBACK_DAYS", "7"))
USGS_INITIAL_LOOKBACK_DAYS = 90
USGS_CHUNK_DAYS = 30
USGS_MAX_EVENTS_LIMIT = 20000

# Philippines geographic bounding box for USGS FDSN Event API
PH_BOUNDING_BOX = {
    "minlatitude": 4.5,
    "maxlatitude": 21.5,
    "minlongitude": 116.0,
    "maxlongitude": 127.0,
}


# ----------------------------------------------------------------------------
# Open-Meteo Weather Pipeline Constants
# ----------------------------------------------------------------------------
WEATHER_PIPELINE_NAME = "open_meteo_weather"
OPEN_METEO_ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
OPEN_METEO_FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
OPEN_METEO_TIMEZONE = "Asia/Manila"
OPEN_METEO_ARCHIVE_LAG_DAYS = 5
WEATHER_LOOKBACK_DAYS = int(os.getenv("WEATHER_LOOKBACK_DAYS", "7"))
WEATHER_INITIAL_LOOKBACK_DAYS = 90
WEATHER_BATCH_SIZE = 20
WEATHER_CHUNK_DAYS = 60
WEATHER_REQUEST_PAUSE_SECONDS = 0.5
WEATHER_DAILY_VARIABLES = (
    "precipitation_sum",
    "wind_gusts_10m_max",
    "temperature_2m_max",
    "temperature_2m_min",
    "weather_code",
)
