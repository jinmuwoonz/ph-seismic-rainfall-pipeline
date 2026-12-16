"""Database connection, schema initialization, and watermark helpers."""

from __future__ import annotations

import argparse
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import psycopg2
from psycopg2.extensions import connection as PgConnection

from src.config import (
    DB_CONNECT_TIMEOUT_SECONDS,
    INIT_RAW_SCHEMA_SQL,
    PIPELINE_SCHEMAS,
    DatabaseConfig,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
logger = logging.getLogger(__name__)


def get_connection() -> PgConnection:
    """Open a PostgreSQL connection to Supabase using the Session Pooler config."""
    cfg = DatabaseConfig.from_env()
    return psycopg2.connect(
        host=cfg.host,
        port=cfg.port,
        dbname=cfg.dbname,
        user=cfg.user,
        password=cfg.password,
        sslmode=cfg.sslmode,
        connect_timeout=DB_CONNECT_TIMEOUT_SECONDS,
    )


def execute_sql_file(conn: PgConnection, sql_path: Path) -> None:
    """Execute a SQL file inside a single transaction."""
    sql_text = sql_path.read_text(encoding="utf-8")
    with conn.cursor() as cur:
        cur.execute(sql_text)
    conn.commit()
    logger.info("Executed SQL file: %s", sql_path.name)


def init_raw_schema(conn: PgConnection) -> None:
    """Create raw, staging, marts schemas and base raw tables idempotently."""
    execute_sql_file(conn, INIT_RAW_SCHEMA_SQL)


def check_connection(conn: PgConnection) -> None:
    """Run a lightweight connectivity check and log database info + existing schemas."""
    with conn.cursor() as cur:
        cur.execute("SELECT current_database(), current_user, version();")
        db_name, db_user, pg_version = cur.fetchone()

        cur.execute(
            """
            SELECT schema_name
            FROM information_schema.schemata
            WHERE schema_name = ANY(%s)
            ORDER BY schema_name;
            """,
            (list(PIPELINE_SCHEMAS),),
        )
        schemas = [row[0] for row in cur.fetchall()]

    logger.info("Connected to database='%s' as user='%s'", db_name, db_user)
    logger.info("Server version: %s", pg_version.split(",")[0])
    logger.info("Pipeline schemas present: %s", schemas if schemas else "none yet (run --init)")


def get_watermark(conn: PgConnection, pipeline_name: str) -> Optional[datetime]:
    """Fetch the last saved UTC watermark for a pipeline, or None on first run."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT last_watermark_utc
            FROM raw.pipeline_watermarks
            WHERE pipeline_name = %s;
            """,
            (pipeline_name,),
        )
        row = cur.fetchone()
    return row[0] if row else None


def upsert_watermark(
    conn: PgConnection,
    pipeline_name: str,
    watermark_utc: datetime,
    rows_affected: int,
    status: str = "success",
    notes: Optional[str] = None,
    allow_rewind: bool = False,
) -> None:
    """
    Update a pipeline's watermark safely.

    By default (allow_rewind=False), GREATEST() prevents historical backfills from
    accidentally rolling the watermark backwards.
    """
    if watermark_utc.tzinfo is None:
        watermark_utc = watermark_utc.replace(tzinfo=timezone.utc)

    watermark_expr = (
        "EXCLUDED.last_watermark_utc"
        if allow_rewind
        else "GREATEST(raw.pipeline_watermarks.last_watermark_utc, EXCLUDED.last_watermark_utc)"
    )

    with conn.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO raw.pipeline_watermarks (
                pipeline_name,
                last_watermark_utc,
                last_run_at_utc,
                last_run_status,
                rows_affected,
                notes
            )
            VALUES (%s, %s, NOW(), %s, %s, %s)
            ON CONFLICT (pipeline_name) DO UPDATE SET
                last_watermark_utc = {watermark_expr},
                last_run_at_utc = NOW(),
                last_run_status = EXCLUDED.last_run_status,
                rows_affected = EXCLUDED.rows_affected,
                notes = EXCLUDED.notes;
            """,
            (pipeline_name, watermark_utc, status, rows_affected, notes),
        )
    conn.commit()


def main() -> None:
    parser = argparse.ArgumentParser(description="Supabase DB smoke test & schema initializer.")
    parser.add_argument(
        "--init",
        action="store_true",
        help="Run sql/01_init_raw_schema.sql to create raw/staging/marts schemas and base tables.",
    )
    args = parser.parse_args()

    conn = get_connection()
    try:
        if args.init:
            init_raw_schema(conn)
        check_connection(conn)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
