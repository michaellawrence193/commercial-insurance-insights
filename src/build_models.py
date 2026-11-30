"""
build_models.py
---------------
Loads the raw CSVs into a DuckDB database and builds every SQL model, layer
by layer. This is a tiny version of what dbt does: each .sql file in models/
is just a SELECT, and this script wraps it in CREATE TABLE and runs the
files in dependency order.

Layers (each becomes a schema in the database):
    raw           CSVs loaded as-is. Never modified.
    staging       One cleaned model per source table: renamed, cast, deduplicated.
    intermediate  Business-rule checks that flag bad rows instead of dropping them.
    marts         Clean fact and dimension tables that dashboards and models use.
    audit         Every rejected record and the reason it was rejected.
    ml            Model-ready features for the retention model.

Run it from the project root (after generate_data.py):
    python src/build_models.py
"""

from pathlib import Path

import duckdb

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_DIR = PROJECT_ROOT / "data" / "raw"
MODELS_DIR = PROJECT_ROOT / "models"
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"

RAW_TABLES = ["agencies", "accounts", "policies", "claims", "acquisition_costs", "claim_transactions"]

# Build order matters: a model can only select from models built before it.
BUILD_ORDER = [
    "staging/stg_agencies",
    "staging/stg_accounts",
    "staging/stg_policies",
    "staging/stg_claims",
    "staging/stg_acquisition_costs",
    "staging/stg_claim_transactions",
    "intermediate/int_policies_validated",
    "intermediate/int_claims_validated",
    "intermediate/int_acquisition_costs_validated",
    "intermediate/int_claim_transactions_validated",
    "marts/dim_agencies",
    "marts/dim_accounts",
    "marts/fct_policies",
    "marts/fct_claims",
    "marts/fct_acquisition_costs",
    "marts/fct_policy_months",
    "marts/fct_claim_transactions",
    "marts/fct_claim_valuations",
    "marts/agg_loss_development",
    "audit/rejected_records",
    "ml/policy_renewal_features",
]


def load_raw(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("create schema if not exists raw")
    for table in RAW_TABLES:
        csv_path = (RAW_DIR / f"{table}.csv").as_posix()
        # all_varchar: load every column as text, exactly as the source sent it.
        # Deciding types is staging's job, so bad values can't break the load.
        con.execute(f"""
            create or replace table raw.{table} as
            select * from read_csv('{csv_path}', header = true, all_varchar = true)
        """)


def build_model(con: duckdb.DuckDBPyConnection, model: str) -> int:
    schema, name = model.split("/")
    sql = (MODELS_DIR / f"{model}.sql").read_text()
    con.execute(f"create schema if not exists {schema}")
    con.execute(f"create or replace table {schema}.{name} as {sql}")
    return con.execute(f"select count(*) from {schema}.{name}").fetchone()[0]


def main():
    if not RAW_DIR.exists():
        raise SystemExit("No raw data found. Run: python src/generate_data.py")

    con = duckdb.connect(str(DB_PATH))
    print("Loading raw CSVs...")
    load_raw(con)

    print("Building models...")
    for model in BUILD_ORDER:
        rows = build_model(con, model)
        print(f"  {model:<42} {rows:>7,} rows")

    rejected = con.execute("""
        select source_table, dq_issue, count(*) as n
        from audit.rejected_records group by all order by all
    """).fetchall()
    print("\nRejected records (see audit.rejected_records):")
    for source, issue, n in rejected:
        print(f"  {source:<18} {issue:<38} {n}")

    con.close()
    print(f"\nWarehouse written to {DB_PATH}")


if __name__ == "__main__":
    main()
