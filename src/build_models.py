"""
build_models.py
---------------
Builds the warehouse in two steps, the standard "ELT" pattern:

    1. EXTRACT + LOAD (Python): copy the raw CSVs into the `raw` schema of a
       DuckDB database, every column as text, exactly as the source sent it.
    2. TRANSFORM (dbt): `dbt build` runs every SQL model in models/, in the
       order their ref() dependencies require, and tests each model right
       after building it. If a test fails, everything downstream of it is
       skipped -- bad data never reaches the dashboard.

Layers (each becomes a schema in the database):
    raw           CSVs loaded as-is. Never modified.
    staging       One cleaned model per source table: renamed, cast, deduplicated.
    intermediate  Business-rule checks that flag bad rows instead of dropping them.
    marts         Clean fact and dimension tables that dashboards and models use.
    audit         Every rejected record and the reason it was rejected.
    ml            Model-ready features for the retention model.

Run it from the project root (after generate_data.py):
    python src/build_models.py

To browse model documentation and the lineage graph:
    dbt docs generate --profiles-dir .
    dbt docs serve --profiles-dir .
"""

import json
import os
import subprocess
import sys
from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"

RAW_TABLES = ["agencies", "accounts", "policies", "claims", "acquisition_costs", "claim_transactions"]


def load_raw() -> None:
    with duckdb.connect(str(DB_PATH)) as con:
        con.execute("create schema if not exists raw")
        for table in RAW_TABLES:
            csv_path = (RAW_DIR / f"{table}.csv").as_posix()
            # all_varchar: deciding types is staging's job, so bad values can't break the load
            con.execute(f"""
                create or replace table raw.{table} as
                select * from read_csv('{csv_path}', header = true, all_varchar = true)
            """)


def run_dbt_build() -> None:
    # Run dbt in its own process: it holds its database connection open until
    # the process ends, which would otherwise lock out the dashboard and tests.
    env = {**os.environ, "KEYSTONE_DB_PATH": str(DB_PATH)}       # profiles.yml reads this
    completed = subprocess.run(
        [sys.executable, "-c", "from dbt.cli.main import cli; cli()",
         "build", "--project-dir", str(PROJECT_ROOT), "--profiles-dir", str(PROJECT_ROOT),
         "--quiet", "--no-use-colors"],                            # print only problems
        env=env, cwd=PROJECT_ROOT)
    if completed.returncode != 0:
        raise SystemExit("dbt build failed: see the errors above (a model or a test).")
    results = json.loads((PROJECT_ROOT / "target" / "run_results.json").read_text())["results"]
    built = sum(r["unique_id"].startswith("model.") for r in results)
    tested = sum(r["unique_id"].startswith("test.") for r in results)
    print(f"  dbt built {built} models and passed {tested} tests")


def main():
    if not RAW_DIR.exists():
        raise SystemExit("No raw data found. Run: python src/generate_data.py")

    print("Loading raw CSVs...")
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    load_raw()

    print("Building and testing models with dbt...")
    run_dbt_build()

    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        rejected = con.execute("""
            select source_table, dq_issue, count(*) as n
            from audit.rejected_records group by all order by all
        """).fetchall()
    print("\nRejected records (see audit.rejected_records):")
    for source, issue, n in rejected:
        print(f"  {source:<18} {issue:<38} {n}")
    print(f"\nWarehouse written to {DB_PATH}")


if __name__ == "__main__":
    main()
