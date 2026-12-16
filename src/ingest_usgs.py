"""Incremental and backfill ingestion script for USGS Philippines earthquakes."""

from __future__ import annotations

import argparse
import json
import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional, Tuple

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
    PH_BOUNDING_BOX,
    USGS_API_URL,
    USGS_CHUNK_DAYS,
    USGS_INITIAL_LOOKBACK_DAYS,
    USGS_LOOKBACK_DAYS,
    USGS_MAX_EVENTS_LIMIT,
    USGS_PIPELINE_NAME,
)
from src.db import get_connection, get_watermark, init_raw_schema, upsert_watermark

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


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


def iter_time_chunks(
    start_utc: datetime, end_utc: datetime, chunk_days: int = USGS_CHUNK_DAYS
) -> Iterable[Tuple[datetime, datetime]]:
    """Split a UTC time window into safe chunks so no request hits USGS's 20,000-event cap."""
    cursor = start_utc
    delta = timedelta(days=chunk_days)
    while cursor < end_utc:
        chunk_end = min(cursor + delta, end_utc)
        yield cursor, chunk_end
        cursor = chunk_end


def epoch_ms_to_utc(epoch_ms: Optional[int]) -> Optional[datetime]:
    """Convert USGS epoch milliseconds to timezone-aware UTC datetime."""
    if epoch_ms is None:
        return None
    return datetime.fromtimestamp(epoch_ms / 1000.0, tz=timezone.utc)


def fetch_usgs_chunk(
    session: requests.Session, start_utc: datetime, end_utc: datetime
) -> List[Dict[str, Any]]:
    """Fetch USGS GeoJSON earthquake features for the Philippines bounding box."""
    params = {
        "format": "geojson",
        "starttime": start_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "endtime": end_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "orderby": "time-asc",
        **PH_BOUNDING_BOX,
    }
    logger.info(
        "Requesting USGS events from %s to %s",
        params["starttime"],
        params["endtime"],
    )
    response = session.get(USGS_API_URL, params=params, timeout=HTTP_TIMEOUT_SECONDS)
    response.raise_for_status()
    payload = response.json()

    features = payload.get("features", [])
    if len(features) >= USGS_MAX_EVENTS_LIMIT:
        raise RuntimeError(
            f"Chunk {params['starttime']}..{params['endtime']} returned {len(features)} events "
            f"(USGS limit={USGS_MAX_EVENTS_LIMIT}). Re-run with a smaller --chunk-days value."
        )

    logger.info("Received %d features from USGS", len(features))
    return features


def parse_features(features: List[Dict[str, Any]]) -> List[Tuple[Any, ...]]:
    """
    Parse raw GeoJSON features into database row tuples, deduplicating by event_id.

    Deduplicating in memory prevents PostgreSQL's
    `ON CONFLICT DO UPDATE command cannot affect row a second time` error.
    """
    deduped: Dict[str, Tuple[Any, ...]] = {}
    skipped = 0

    for feature in features:
        event_id = feature.get("id")
        props = feature.get("properties") or {}
        geom = feature.get("geometry") or {}
        coords = geom.get("coordinates") or []

        occurred_at = epoch_ms_to_utc(props.get("time"))
        if not event_id or occurred_at is None or len(coords) < 2:
            skipped += 1
            continue

        longitude, latitude = coords[0], coords[1]
        depth_km = coords[2] if len(coords) >= 3 else None
        if latitude is None or longitude is None:
            skipped += 1
            continue

        updated_at = epoch_ms_to_utc(props.get("updated"))
        row = (
            str(event_id),
            occurred_at,
            updated_at,
            props.get("mag"),
            props.get("magType"),
            depth_km,
            float(latitude),
            float(longitude),
            props.get("place"),
            props.get("status"),
            props.get("type"),
            props.get("tsunami"),
            props.get("sig"),
            props.get("url"),
            json.dumps(feature),
        )

        # If a duplicate event_id appears in the same batch, keep the newer updated_at
        existing = deduped.get(str(event_id))
        if existing is None or (
            updated_at is not None and (existing[2] is None or updated_at >= existing[2])
        ):
            deduped[str(event_id)] = row

    if skipped:
        logger.warning("Skipped %d malformed USGS feature(s) missing required fields", skipped)

    return list(deduped.values())


def upsert_earthquakes(conn: PgConnection, rows: List[Tuple[Any, ...]]) -> int:
    """Batch-upsert parsed earthquake rows into raw.usgs_earthquakes idempotently."""
    if not rows:
        return 0

    sql = """
        INSERT INTO raw.usgs_earthquakes (
            event_id,
            occurred_at_utc,
            updated_at_utc,
            magnitude,
            mag_type,
            depth_km,
            latitude,
            longitude,
            place,
            status,
            event_type,
            tsunami,
            sig,
            url,
            raw_payload,
            ingested_at_utc
        )
        VALUES %s
        ON CONFLICT (event_id) DO UPDATE SET
            occurred_at_utc = EXCLUDED.occurred_at_utc,
            updated_at_utc  = EXCLUDED.updated_at_utc,
            magnitude       = EXCLUDED.magnitude,
            mag_type        = EXCLUDED.mag_type,
            depth_km        = EXCLUDED.depth_km,
            latitude        = EXCLUDED.latitude,
            longitude       = EXCLUDED.longitude,
            place           = EXCLUDED.place,
            status          = EXCLUDED.status,
            event_type      = EXCLUDED.event_type,
            tsunami         = EXCLUDED.tsunami,
            sig             = EXCLUDED.sig,
            url             = EXCLUDED.url,
            raw_payload     = EXCLUDED.raw_payload,
            ingested_at_utc = NOW();
    """
    template = (
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, NOW())"
    )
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


def resolve_window(
    conn: PgConnection,
    start_date: Optional[date],
    end_date: Optional[date],
    initial_days: int,
) -> Tuple[datetime, datetime, str]:
    """Determine UTC start/end timestamps and run mode (incremental vs backfill)."""
    now_utc = datetime.now(timezone.utc)

    if start_date or end_date:
        if not (start_date and end_date):
            raise ValueError("Provide both --start-date and --end-date for backfill mode.")
        if start_date > end_date:
            raise ValueError(f"--start-date ({start_date}) cannot be after --end-date ({end_date}).")

        start_utc = datetime(start_date.year, start_date.month, start_date.day, tzinfo=timezone.utc)
        end_of_day = datetime(
            end_date.year, end_date.month, end_date.day, 23, 59, 59, tzinfo=timezone.utc
        )
        end_utc = min(end_of_day, now_utc)
        mode = f"backfill ({start_date.isoformat()}..{end_date.isoformat()})"
        return start_utc, end_utc, mode

    last_watermark = get_watermark(conn, USGS_PIPELINE_NAME)
    if last_watermark is not None:
        start_utc = last_watermark - timedelta(days=USGS_LOOKBACK_DAYS)
        mode = f"incremental (watermark={last_watermark.isoformat()}, lookback={USGS_LOOKBACK_DAYS}d)"
    else:
        start_utc = now_utc - timedelta(days=initial_days)
        mode = f"initial_bootstrap ({initial_days}d)"

    return start_utc, now_utc, mode


def run_ingestion(
    start_date: Optional[date] = None,
    end_date: Optional[date] = None,
    initial_days: int = USGS_INITIAL_LOOKBACK_DAYS,
    chunk_days: int = USGS_CHUNK_DAYS,
) -> int:
    """Execute chunked USGS ingestion and update pipeline watermark safely."""
    conn = get_connection()
    session = build_http_session()
    total_upserted = 0

    try:
        # Ensure raw schema/tables exist idempotently before querying watermarks
        init_raw_schema(conn)

        start_utc, end_utc, mode = resolve_window(conn, start_date, end_date, initial_days)
        logger.info("Starting USGS ingestion | mode=%s", mode)

        for chunk_start, chunk_end in iter_time_chunks(start_utc, end_utc, chunk_days=chunk_days):
            features = fetch_usgs_chunk(session, chunk_start, chunk_end)
            rows = parse_features(features)
            written = upsert_earthquakes(conn, rows)
            total_upserted += written
            logger.info(
                "Upserted %d event(s) for chunk %s..%s",
                written,
                chunk_start.strftime("%Y-%m-%d"),
                chunk_end.strftime("%Y-%m-%d"),
            )

        # Advance watermark only after ALL chunks succeed; GREATEST() prevents backfill rewind
        upsert_watermark(
            conn=conn,
            pipeline_name=USGS_PIPELINE_NAME,
            watermark_utc=end_utc,
            rows_affected=total_upserted,
            status="success",
            notes=mode,
            allow_rewind=False,
        )
        logger.info(
            "USGS ingestion completed successfully | total_upserted=%d | watermark_candidate=%s",
            total_upserted,
            end_utc.isoformat(),
        )
        return total_upserted
    except Exception:
        conn.rollback()
        logger.exception("USGS ingestion failed; watermark was NOT advanced.")
        raise
    finally:
        session.close()
        conn.close()


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Incremental and backfill ingestion for USGS Philippines earthquakes."
    )
    parser.add_argument(
        "--start-date",
        type=parse_iso_date,
        default=None,
        help="Backfill start date in UTC (YYYY-MM-DD). Must be paired with --end-date.",
    )
    parser.add_argument(
        "--end-date",
        type=parse_iso_date,
        default=None,
        help="Backfill end date in UTC (YYYY-MM-DD). Must be paired with --start-date.",
    )
    parser.add_argument(
        "--initial-days",
        type=int,
        default=USGS_INITIAL_LOOKBACK_DAYS,
        help=f"Days to fetch on first run when no watermark exists (default: {USGS_INITIAL_LOOKBACK_DAYS}).",
    )
    parser.add_argument(
        "--chunk-days",
        type=int,
        default=USGS_CHUNK_DAYS,
        help=f"Days per USGS API request chunk (default: {USGS_CHUNK_DAYS}).",
    )
    args = parser.parse_args()

    run_ingestion(
        start_date=args.start_date,
        end_date=args.end_date,
        initial_days=args.initial_days,
        chunk_days=args.chunk_days,
    )


if __name__ == "__main__":
    main()
