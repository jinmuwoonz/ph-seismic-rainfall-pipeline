"""Incremental and backfill ingestion script for Open-Meteo daily Philippines weather.

Reads the 83 monitored provincial coordinates from dbt_project/seeds/ph_locations.csv,
splits date ranges cleanly between Open-Meteo's Historical Archive API (reanalysis) and
Forecast API (recent completed days within the archive lag window), batches requests
politely, and performs idempotent UPSERTs into raw.open_meteo_weather.
"""

from __future__ import annotations

import argparse
import csv
import json
import logging
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

import requests
from psycopg2.extensions import connection as PgConnection
from psycopg2.extras import execute_values
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from src.config import (
    DB_BATCH_PAGE_SIZE,
    HTTP_BACKOFF_FACTOR,
    HTTP_MAX_RETRIES,
    HTTP_RETRY_STATUS_CODES,
    HTTP_TIMEOUT_SECONDS,
    HTTP_USER_AGENT,
    OPEN_METEO_ARCHIVE_LAG_DAYS,
    OPEN_METEO_ARCHIVE_URL,
    OPEN_METEO_FORECAST_URL,
    OPEN_METEO_TIMEZONE,
    PH_LOCATIONS_SEED_CSV,
    WEATHER_BATCH_SIZE,
    WEATHER_CHUNK_DAYS,
    WEATHER_DAILY_VARIABLES,
    WEATHER_INITIAL_LOOKBACK_DAYS,
    WEATHER_LOOKBACK_DAYS,
    WEATHER_PIPELINE_NAME,
    WEATHER_REQUEST_PAUSE_SECONDS,
)
from src.db import get_connection, get_watermark, init_raw_schema, upsert_watermark

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)

# Philippine Standard Time is fixed UTC+8 year-round (no DST)
PHT = timezone(timedelta(hours=8))


@dataclass(frozen=True)
class LocationPoint:
    location_id: str
    latitude: float
    longitude: float


def build_http_session() -> requests.Session:
    """Create a requests Session configured with exponential backoff retries."""
    retry_strategy = Retry(
        total=HTTP_MAX_RETRIES,
        connect=HTTP_MAX_RETRIES,
        read=HTTP_MAX_RETRIES,
        status=HTTP_MAX_RETRIES,
        backoff_factor=HTTP_BACKOFF_FACTOR,
        status_forcelist=list(HTTP_RETRY_STATUS_CODES),
        allowed_methods=["GET"],
        respect_retry_after_header=True,
    )
    adapter = HTTPAdapter(max_retries=retry_strategy)
    session = requests.Session()
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    session.headers.update({"User-Agent": HTTP_USER_AGENT})
    return session


def load_monitored_locations(csv_path: Path = PH_LOCATIONS_SEED_CSV) -> List[LocationPoint]:
    """Load monitored provincial coordinates from ph_locations.csv."""
    if not csv_path.exists():
        raise FileNotFoundError(
            f"Seed file not found at {csv_path}. Run `python -m src.build_locations_seed` first."
        )

    locations: List[LocationPoint] = []
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            locations.append(
                LocationPoint(
                    location_id=row["location_id"].strip(),
                    latitude=float(row["latitude"]),
                    longitude=float(row["longitude"]),
                )
            )

    if not locations:
        raise ValueError(f"No locations found in {csv_path}.")
    return locations


def iter_batches(
    items: Sequence[LocationPoint], batch_size: int = WEATHER_BATCH_SIZE
) -> Iterable[Sequence[LocationPoint]]:
    """Yield fixed-size location batches for Open-Meteo multi-coordinate requests."""
    for idx in range(0, len(items), batch_size):
        yield items[idx : idx + batch_size]


def iter_date_chunks(
    start_d: date, end_d: date, chunk_days: int = WEATHER_CHUNK_DAYS
) -> Iterable[Tuple[date, date]]:
    """Split an inclusive date range into safe multi-day chunks."""
    cursor = start_d
    step = timedelta(days=chunk_days - 1)
    while cursor <= end_d:
        chunk_end = min(cursor + step, end_d)
        yield cursor, chunk_end
        cursor = chunk_end + timedelta(days=1)


def split_archive_and_forecast(
    start_d: date, end_d: date, today_pht: date
) -> List[Tuple[str, str, date, date]]:
    """
    Split [start_d, end_d] into Historical Archive vs. recent Forecast segments.

    Open-Meteo's ERA5 Archive API has a ~5-day publication lag. Older dates use
    the Archive API ('archive'), while the most recent completed days use the
    Forecast API ('forecast') and are automatically upgraded on later lookback runs.
    """
    archive_cutoff = today_pht - timedelta(days=OPEN_METEO_ARCHIVE_LAG_DAYS)
    segments: List[Tuple[str, str, date, date]] = []

    if start_d <= archive_cutoff:
        seg_end = min(end_d, archive_cutoff)
        segments.append(("archive", OPEN_METEO_ARCHIVE_URL, start_d, seg_end))

    forecast_start = max(start_d, archive_cutoff + timedelta(days=1))
    if forecast_start <= end_d:
        segments.append(("forecast", OPEN_METEO_FORECAST_URL, forecast_start, end_d))

    return segments


def fetch_open_meteo_batch(
    session: requests.Session,
    api_url: str,
    batch: Sequence[LocationPoint],
    start_d: date,
    end_d: date,
) -> List[Dict[str, Any]]:
    """Fetch daily weather JSON for a batch of locations over [start_d, end_d]."""
    params = {
        "latitude": ",".join(f"{loc.latitude:.4f}" for loc in batch),
        "longitude": ",".join(f"{loc.longitude:.4f}" for loc in batch),
        "start_date": start_d.isoformat(),
        "end_date": end_d.isoformat(),
        "daily": ",".join(WEATHER_DAILY_VARIABLES),
        "timezone": OPEN_METEO_TIMEZONE,
    }
    response = session.get(api_url, params=params, timeout=HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    payload = response.json()

    # Open-Meteo returns a dict for 1 coordinate, or a list of dicts for multiple coordinates
    results = payload if isinstance(payload, list) else [payload]
    if len(results) != len(batch):
        raise RuntimeError(
            f"Open-Meteo returned {len(results)} result(s) for batch of {len(batch)} location(s)."
        )
    return results


def parse_batch_results(
    batch: Sequence[LocationPoint],
    results: List[Dict[str, Any]],
    source_type: str,
) -> List[Tuple[Any, ...]]:
    """Parse Open-Meteo daily arrays into deduplicated database row tuples."""
    deduped: Dict[Tuple[str, date], Tuple[Any, ...]] = {}

    for loc, item in zip(batch, results):
        daily = item.get("daily") or {}
        dates = daily.get("time") or []
        precip_list = daily.get("precipitation_sum") or []
        gust_list = daily.get("wind_gusts_10m_max") or []
        tmax_list = daily.get("temperature_2m_max") or []
        tmin_list = daily.get("temperature_2m_min") or []
        wcode_list = daily.get("weather_code") or []

        for idx, raw_date in enumerate(dates):
            w_date = date.fromisoformat(raw_date)
            precip = precip_list[idx] if idx < len(precip_list) else None
            gust = gust_list[idx] if idx < len(gust_list) else None
            tmax = tmax_list[idx] if idx < len(tmax_list) else None
            tmin = tmin_list[idx] if idx < len(tmin_list) else None
            wcode = wcode_list[idx] if idx < len(wcode_list) else None

            # Skip completely empty lag days (e.g., archive day not yet published)
            if precip is None and gust is None and tmax is None and tmin is None:
                continue

            daily_slice = {
                "date": raw_date,
                "precipitation_sum": precip,
                "wind_gusts_10m_max": gust,
                "temperature_2m_max": tmax,
                "temperature_2m_min": tmin,
                "weather_code": wcode,
                "source_type": source_type,
            }
            deduped[(loc.location_id, w_date)] = (
                loc.location_id,
                w_date,
                precip,
                gust,
                tmax,
                tmin,
                int(wcode) if wcode is not None else None,
                source_type,
                json.dumps(daily_slice),
            )

    return list(deduped.values())


def upsert_weather_rows(conn: PgConnection, rows: List[Tuple[Any, ...]]) -> int:
    """
    Batch-upsert daily weather rows into raw.open_meteo_weather idempotently.

    Uses COALESCE() on nullable metrics so an incomplete archive lag day never
    overwrites valid existing forecast values with NULL.
    """
    if not rows:
        return 0

    sql = """
        INSERT INTO raw.open_meteo_weather (
            location_id,
            weather_date,
            precipitation_sum_mm,
            wind_gusts_10m_max_kmh,
            temperature_2m_max_c,
            temperature_2m_min_c,
            weather_code,
            data_source_type,
            raw_payload,
            ingested_at_utc
        )
        VALUES %s
        ON CONFLICT (location_id, weather_date) DO UPDATE SET
            precipitation_sum_mm   = COALESCE(EXCLUDED.precipitation_sum_mm, raw.open_meteo_weather.precipitation_sum_mm),
            wind_gusts_10m_max_kmh = COALESCE(EXCLUDED.wind_gusts_10m_max_kmh, raw.open_meteo_weather.wind_gusts_10m_max_kmh),
            temperature_2m_max_c   = COALESCE(EXCLUDED.temperature_2m_max_c, raw.open_meteo_weather.temperature_2m_max_c),
            temperature_2m_min_c   = COALESCE(EXCLUDED.temperature_2m_min_c, raw.open_meteo_weather.temperature_2m_min_c),
            weather_code           = COALESCE(EXCLUDED.weather_code, raw.open_meteo_weather.weather_code),
            data_source_type       = CASE
                                         WHEN EXCLUDED.precipitation_sum_mm IS NOT NULL THEN EXCLUDED.data_source_type
                                         ELSE raw.open_meteo_weather.data_source_type
                                     END,
            raw_payload            = EXCLUDED.raw_payload,
            ingested_at_utc        = NOW();
    """
    template = "(%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, NOW())"
    with conn.cursor() as cur:
        execute_values(cur, sql, rows, template=template, page_size=DB_BATCH_PAGE_SIZE)
    conn.commit()
    return len(rows)


def parse_iso_date(value: str) -> date:
    """Parse YYYY-MM-DD date string from CLI arguments."""
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"Invalid date '{value}'. Expected format: YYYY-MM-DD."
        ) from exc


def resolve_date_window(
    conn: PgConnection,
    start_date: Optional[date],
    end_date: Optional[date],
    initial_days: int,
) -> Tuple[date, date, date, str]:
    """Determine inclusive PHT start/end dates and run mode (incremental vs backfill)."""
    today_pht = datetime.now(PHT).date()
    yesterday_pht = today_pht - timedelta(days=1)

    if start_date or end_date:
        if not (start_date and end_date):
            raise ValueError("Provide both --start-date and --end-date for backfill mode.")
        if start_date > end_date:
            raise ValueError(f"--start-date ({start_date}) cannot be after --end-date ({end_date}).")
        clamped_end = min(end_date, yesterday_pht)
        if start_date > clamped_end:
            raise ValueError(
                f"Requested range ({start_date}..{end_date}) has no completed days yet "
                f"(latest completed PHT date is {yesterday_pht})."
            )
        mode = f"backfill ({start_date.isoformat()}..{clamped_end.isoformat()})"
        return start_date, clamped_end, today_pht, mode

    last_watermark = get_watermark(conn, WEATHER_PIPELINE_NAME)
    if last_watermark is not None:
        last_date = last_watermark.date()
        start_d = last_date - timedelta(days=WEATHER_LOOKBACK_DAYS)
        mode = f"incremental (watermark={last_date.isoformat()}, lookback={WEATHER_LOOKBACK_DAYS}d)"
    else:
        start_d = yesterday_pht - timedelta(days=initial_days - 1)
        mode = f"initial_bootstrap ({initial_days}d)"

    return start_d, yesterday_pht, today_pht, mode


def run_ingestion(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    initial_days: int = WEATHER_INITIAL_LOOKBACK_DAYS,
    batch_size: int = WEATHER_BATCH_SIZE,
    chunk_days: int = WEATHER_CHUNK_DAYS,
) -> int:
    """Execute batched Open-Meteo daily weather ingestion and advance watermark safely."""
    locations = load_monitored_locations()
    conn = get_connection()
    session = build_http_session()
    total_upserted = 0

    try:
        init_raw_schema(conn)
        start_d, end_d, today_pht, mode = resolve_date_window(
            conn, start_date, end_date, initial_days
        )
        segments = split_archive_and_forecast(start_d, end_d, today_pht)
        logger.info(
            "Starting Open-Meteo ingestion | locations=%d | mode=%s | segments=%s",
            len(locations),
            mode,
            [(seg[0], seg[2].isoformat(), seg[3].isoformat()) for seg in segments],
        )

        for source_type, api_url, seg_start, seg_end in segments:
            for chunk_start, chunk_end in iter_date_chunks(seg_start, seg_end, chunk_days):
                chunk_rows: List[Tuple[Any, ...]] = []
                for batch_idx, batch in enumerate(iter_batches(locations, batch_size), 1):
                    results = fetch_open_meteo_batch(
                        session, api_url, batch, chunk_start, chunk_end
                    )
                    chunk_rows.extend(parse_batch_results(batch, results, source_type))
                    if WEATHER_REQUEST_PAUSE_SECONDS > 0:
                        time.sleep(WEATHER_REQUEST_PAUSE_SECONDS)
                    logger.info(
                        "Fetched %s batch %d (%d locs) for %s..%s",
                        source_type,
                        batch_idx,
                        len(batch),
                        chunk_start.isoformat(),
                        chunk_end.isoformat(),
                    )

                written = upsert_weather_rows(conn, chunk_rows)
                total_upserted += written
                logger.info(
                    "Upserted %d weather row(s) [%s] for %s..%s",
                    written,
                    source_type,
                    chunk_start.isoformat(),
                    chunk_end.isoformat(),
                )

        watermark_dt = datetime(end_d.year, end_d.month, end_d.day, tzinfo=timezone.utc)
        upsert_watermark(
            conn=conn,
            pipeline_name=WEATHER_PIPELINE_NAME,
            watermark_utc=watermark_dt,
            rows_affected=total_upserted,
            status="success",
            notes=mode,
            allow_rewind=False,
        )
        logger.info(
            "Open-Meteo ingestion completed successfully | total_upserted=%d | watermark_candidate=%s",
            total_upserted,
            end_d.isoformat(),
        )
        return total_upserted
    except Exception:
        conn.rollback()
        logger.exception("Open-Meteo ingestion failed; watermark was NOT advanced.")
        raise
    finally:
        session.close()
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Incremental and backfill ingestion for Open-Meteo daily Philippines weather."
    )
    parser.add_argument(
        "--start-date",
        type=parse_iso_date,
        default=None,
        help="Backfill start date in PHT (YYYY-MM-DD). Must be paired with --end-date.",
    )
    parser.add_argument(
        "--end-date",
        type=parse_iso_date,
        default=None,
        help="Backfill end date in PHT (YYYY-MM-DD). Must be paired with --start-date.",
    )
    parser.add_argument(
        "--initial-days",
        type=int,
        default=WEATHER_INITIAL_LOOKBACK_DAYS,
        help=f"Completed days to fetch on first run when no watermark exists (default: {WEATHER_INITIAL_LOOKBACK_DAYS}).",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=WEATHER_BATCH_SIZE,
        help=f"Locations per Open-Meteo HTTP request (default: {WEATHER_BATCH_SIZE}).",
    )
    parser.add_argument(
        "--chunk-days",
        type=int,
        default=WEATHER_CHUNK_DAYS,
        help=f"Days per Open-Meteo date chunk (default: {WEATHER_CHUNK_DAYS}).",
    )
    args = parser.parse_args()

    run_ingestion(
        start_date=args.start_date,
        end_date=args.end_date,
        initial_days=args.initial_days,
        batch_size=args.batch_size,
        chunk_days=args.chunk_days,
    )


if __name__ == "__main__":
    main()
