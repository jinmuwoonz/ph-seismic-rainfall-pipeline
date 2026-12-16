"""Thin CLI wrapper that loads .env and runs dbt Core against dbt_project/."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from src.config import DBT_PROJECT_DIR, DatabaseConfig


def main() -> int:
    # Validate required Supabase credentials are present in .env / environment
    DatabaseConfig.from_env()

    dbt_args = sys.argv[1:]
    if not dbt_args:
        print("Usage: python -m src.run_dbt <dbt-subcommand> [args...]")
        print("Examples: debug | seed | run | test | source freshness")
        return 1

    # Locate dbt executable inside the active virtual environment
    venv_scripts = Path(sys.executable).parent
    dbt_exe = venv_scripts / ("dbt.exe" if os.name == "nt" else "dbt")
    dbt_cmd = str(dbt_exe) if dbt_exe.exists() else "dbt"

    cmd = [
        dbt_cmd,
        *dbt_args,
        "--project-dir",
        str(DBT_PROJECT_DIR),
        "--profiles-dir",
        str(DBT_PROJECT_DIR),
    ]
    result = subprocess.run(cmd, env=os.environ.copy(), check=False)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
