"""
mcp_server.py
-------------
An MCP (Model Context Protocol) server so an AI assistant such as Claude can
answer questions about Keystone Mutual's book, like:
    "What's the loss ratio for contractors, and is it getting better?"
    "What renewal increase earns the most for unprofitable accounts?"
    "Which restaurant policies renewing soon are most likely to leave?"

Same design as the dashboard, built for an AI consumer:

1. CURATED METRICS. Standard numbers come from metrics.py and economics.py --
   the same code the dashboard uses -- with definitions in every result, so
   the AI can't invent its own formula for "loss ratio".

2. GOVERNED ACCESS. run_sql queries an in-memory copy of ONLY the marts, ml
   and audit layers. Owner names, emails, phone numbers and tax IDs live in
   raw/staging, which are never copied in, so they can't be reached at all.
   File access is disabled and only single SELECT statements run.

Run the pipeline first (generate_data, build_models, train_model), then
connect this server to Claude Desktop -- see the README.
"""

import re
import sys
from pathlib import Path

import duckdb
import joblib
import pandas as pd
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import economics  # noqa: E402
import metrics  # noqa: E402
import reserving  # noqa: E402
import train_model  # noqa: E402

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"
MODELS_DIR = PROJECT_ROOT / "models"
MODEL_INPUTS = train_model.NUMERIC_FEATURES + train_model.CATEGORICAL_FEATURES

ALLOWED_SCHEMAS = ["marts", "ml", "audit"]
MAX_ROWS = 200

mcp = MCPServer(
    "keystone-insurance",
    instructions=(
        "Data for Keystone Mutual, a fictional insurer of small businesses (Business Owner's "
        "Policies), as of October 1, 2026. Prefer book_summary, pricing_what_if, at_risk_renewals, "
        "claims_summary and loss_development for standard metrics; use list_tables and run_sql "
        "for anything else. "
        f"Valid industries: {', '.join(metrics.INDUSTRIES)}. Report the definitions and caveats "
        "the tools return alongside the numbers."
    ),
)


# ---------------------------------------------------------------------------
# Governed, in-memory copy of the warehouse
# ---------------------------------------------------------------------------
def build_governed_db() -> duckdb.DuckDBPyConnection:
    if not DB_PATH.exists():
        raise RuntimeError("Warehouse not found. Run generate_data.py, build_models.py and train_model.py first.")
    con = duckdb.connect(":memory:")
    con.execute(f"attach '{DB_PATH.as_posix()}' as warehouse (read_only)")
    tables = con.execute(f"""
        select table_schema, table_name from information_schema.tables
        where table_catalog = 'warehouse' and table_schema in {tuple(ALLOWED_SCHEMAS)}
        order by 1, 2
    """).fetchall()
    for schema, table in tables:
        con.execute(f"create schema if not exists {schema}")
        con.execute(f"create table {schema}.{table} as select * from warehouse.{schema}.{table}")
    con.execute("detach warehouse")
    con.execute("set enable_external_access = false")   # no reading files or attaching databases
    con.execute("set lock_configuration = true")        # ...and that can't be switched back on
    return con


DB = build_governed_db()
MODEL = joblib.load(train_model.MODEL_PATH)


def query_df(sql: str, params: list | None = None) -> pd.DataFrame:
    return DB.cursor().execute(sql, params or []).df()


def check_industry(industry: str | None) -> list[str] | None:
    """Accept any capitalization; return the industry as a one-item list for the shared modules."""
    if not industry:
        return None
    match = [i for i in metrics.INDUSTRIES if i.lower() == industry.strip().lower()]
    if not match:
        raise ToolError(f"Unknown industry '{industry}'. Valid: {', '.join(metrics.INDUSTRIES)}")
    return match


def table_description(schema: str, table: str) -> str:
    """Reuse the grain documentation at the top of each SQL model."""
    sql_file = MODELS_DIR / schema / f"{table}.sql"
    if not sql_file.exists():
        if table == "retention_scores":
            return "Grain: one row per active policy. Renewal probability from the model, assuming a 5% increase."
        return ""
    lines = []
    for line in sql_file.read_text().splitlines():
        if not line.startswith("--"):
            break
        lines.append(line.lstrip("- ").strip())
    return " ".join(l for l in lines if l)


def r(value, digits=4):
    return None if value is None else round(float(value), digits)


# ---------------------------------------------------------------------------
# Open-ended questions
# ---------------------------------------------------------------------------
@mcp.tool()
def list_tables() -> list[dict]:
    """List the tables available to run_sql, with each table's grain, description and columns.
    Call this before writing SQL."""
    tables = query_df("""
        select table_schema, table_name from information_schema.tables
        where table_schema not in ('information_schema', 'pg_catalog', 'main') order by 1, 2
    """)
    out = []
    for t in tables.itertuples():
        cols = query_df("""select column_name, data_type from information_schema.columns
                           where table_schema = ? and table_name = ? order by ordinal_position""",
                        [t.table_schema, t.table_name])
        out.append({"table": f"{t.table_schema}.{t.table_name}",
                    "description": table_description(t.table_schema, t.table_name),
                    "columns": dict(zip(cols.column_name, cols.data_type))})
    return out


@mcp.tool()
def run_sql(sql: str) -> dict:
    """Run one read-only SQL query (DuckDB dialect) against the governed tables and return up to
    200 rows. Only a single SELECT or WITH query is allowed. Business owners' personal and tax
    details are not available."""
    statement = sql.strip().rstrip(";").strip()
    if not re.match(r"^(select|with)\b", statement, re.IGNORECASE):
        raise ToolError("Only a single SELECT (or WITH ... SELECT) query is allowed.")
    if ";" in statement:
        raise ToolError("Only one statement per call is allowed.")
    try:
        cursor = DB.cursor()
        cursor.execute(statement)
        columns = [c[0] for c in cursor.description]
        rows = cursor.fetchmany(MAX_ROWS + 1)
    except duckdb.Error as e:
        raise ToolError(f"Query failed: {e}") from e
    return {"columns": columns,
            "rows": [[str(v) if v is not None else None for v in row] for row in rows[:MAX_ROWS]],
            "row_count": min(len(rows), MAX_ROWS),
            "truncated": len(rows) > MAX_ROWS}


# ---------------------------------------------------------------------------
# Curated tools
# ---------------------------------------------------------------------------
@mcp.tool()
def book_summary(industry: str | None = None) -> dict:
    """Headline metrics for the whole book or one industry: policies in force, earned premium,
    loss ratio, expense ratio, combined ratio, underwriting profit, claims and retention for the
    last 12 months, compared with the 12 months before, plus open claims and their reserves."""
    industries = check_industry(industry)
    k = metrics.book_kpis(query_df, industries)

    def fmt(p):
        return {"policies_in_force": p["policies_in_force"], "earned_premium": r(p["earned_premium"], 0),
                "incurred_losses": r(p["incurred_losses"], 0), "loss_ratio": r(p["loss_ratio"]),
                "expense_ratio": r(p["expense_ratio"]), "combined_ratio": r(p["combined_ratio"]),
                "underwriting_profit": r(p["underwriting_profit"], 0),
                "claim_count": p["claim_count"], "retention": r(p["retention"])}

    return {
        "scope": industry or "All industries",
        "last_12_months (Oct 2025 - Sep 2026)": fmt(k["last_12_months"]),
        "prior_12_months (Oct 2024 - Sep 2025)": fmt(k["prior_12_months"]),
        "open_claims": k["open_claims"],
        "open_claim_reserves": r(k["open_claim_reserves"], 0),
        "definitions": metrics.DEFINITIONS,
        "caveats": ["Recent loss ratios are immature: losses not yet reported aren't included, so the "
                    "latest period usually rises as claims come in."],
    }


@mcp.tool()
def pricing_what_if(increase_pct: float, industry: str | None = None) -> dict:
    """Estimate the next 12 months if every active policy (or one industry's) were offered the
    given renewal premium increase (increase_pct as a percent, e.g. 8 for 8%): expected renewals
    and lapses and expected underwriting profit, compared with the standard 5%. Also returns the
    break-even increase overall and for each risk tier (by expected loss ratio)."""
    if not -10 <= increase_pct <= 30:
        raise ToolError("increase_pct should be a percent between -10 and 30, e.g. 8 for 8%.")
    industries = check_industry(industry)
    policies = economics.load_active_policies(query_df)
    if industries:
        policies = policies[policies.industry.isin(industries)]

    def summarize(res):
        return {k: r(v, 0) for k, v in res.items() if k not in ("offer", "policies")}

    curve = economics.offer_curve(policies, MODEL, MODEL_INPUTS)
    tiers = economics.tiered_pricing(policies, MODEL, MODEL_INPUTS)
    return {
        "scope": industry or "All industries",
        "active_policies": len(policies),
        "at_requested_increase": summarize(economics.offer_economics(policies, MODEL, MODEL_INPUTS,
                                                                     increase_pct / 100)),
        "at_standard_5pct": summarize(economics.offer_economics(policies, MODEL, MODEL_INPUTS,
                                                                train_model.STANDARD_OFFER)),
        "break_even_increase_overall": economics.break_even_offer(curve),
        "break_even_by_risk_tier": [
            {"risk_tier": t.risk_tier, "policies": int(t.policies),
             "avg_expected_loss_ratio": r(t.avg_expected_loss_ratio),
             "break_even_increase": t.break_even_offer,
             "expected_profit_at_break_even": r(t.expected_profit_at_best, 0)}
            for t in tiers.itertuples()],
        "definitions": {
            "expected_profit": "12-month underwriting profit: renewing accounts' premium minus commission, "
                               "expenses and expected claims, plus replacement accounts' (after ~3 months) "
                               "minus the cost of winning them.",
            "expected_loss_ratio": "Credibility-weighted blend of the account's own loss history and its "
                                   "industry's average.",
            "break_even_increase": "The increase (0-20%, half-point steps) with the highest expected profit.",
        },
        "caveats": [
            f"Assumes a {economics.EXPENSE_RATIO:.0%} expense ratio, {economics.LOSS_TREND:.0%} loss trend and "
            f"{economics.MONTHS_TO_REPLACE} months to replace a lost account.",
            "Retention effects are associations from a model (test AUC ~0.62), not proven causes.",
            "Real renewal pricing must follow filed rating plans; some states restrict pricing on "
            "likelihood to renew.",
        ],
    }


@mcp.tool()
def at_risk_renewals(days_ahead: int = 90, limit: int = 10, industry: str | None = None) -> list[dict]:
    """Active policies expiring within days_ahead days, most likely to lapse first (at the standard
    5% increase), with each account's expected loss ratio and risk tier. Optionally one industry."""
    industries = check_industry(industry)
    policies = economics.load_active_policies(query_df)
    if industries:
        policies = policies[policies.industry.isin(industries)]
    soon = policies[pd.to_datetime(policies.expiration_date)
                    < pd.Timestamp("2026-10-01") + pd.Timedelta(days=int(days_ahead))].copy()
    soon["p_renew"] = economics.renewal_probability(soon, MODEL, MODEL_INPUTS, train_model.STANDARD_OFFER)
    out = soon.sort_values("p_renew").head(int(min(limit, 100)))
    return [{"policy_id": p.policy_id, "industry": p.industry, "agency_id": p.agency_id,
             "expiration_date": str(pd.Timestamp(p.expiration_date).date()),
             "written_premium": r(p.written_premium, 2), "claims_this_term": int(p.claim_count),
             "expected_loss_ratio": r(p.expected_loss_ratio), "risk_tier": p.risk_tier,
             "chance_of_renewing": r(p.p_renew, 3)} for p in out.itertuples()]


@mcp.tool()
def claims_summary(industry: str | None = None) -> dict:
    """Claims for losses in the last 12 months, by cause of loss: count, incurred losses, average
    claim size and days to close. Optionally one industry."""
    industries = check_industry(industry)
    causes = metrics.claims_by_cause(query_df, industries)
    return {
        "scope": industry or "All industries",
        "period": "Losses occurring Oct 2025 - Sep 2026",
        "total_claims": int(causes.claims.sum()),
        "total_incurred": r(causes.incurred_losses.sum(), 0),
        "by_cause": [{"cause": c.cause_of_loss, "claims": int(c.claims),
                      "incurred": r(c.incurred_losses, 0), "avg_claim": r(c.avg_severity, 0),
                      "avg_days_to_close": r(c.avg_days_to_close, 1)} for c in causes.itertuples()],
        "definitions": {"incurred": "Paid so far plus reserves (estimated amount still owed on open claims)."},
    }


@mcp.tool()
def loss_development(quarters: int = 8) -> dict:
    """Loss development and IBNR for the whole book: how much each recent accident quarter's
    losses are expected to grow, by the chain-ladder and Bornhuetter-Ferguson methods, plus the
    development factors learned from older quarters. quarters = how many recent quarters to show."""
    triangle = reserving.load_triangle(query_df)
    estimates = reserving.estimate_ultimates(triangle).tail(int(min(max(quarters, 1), 19)))
    factors = reserving.development_factors(triangle)
    return {
        "as_of": "2026-09-30",
        "by_accident_quarter": [{
            "accident_quarter": str(pd.Period(e.accident_quarter, "Q")),
            "age_months": int(e.age_months),
            "earned_premium": r(e.earned_premium, 0),
            "recorded_losses": r(e.incurred, 0),
            "percent_developed": r(e.percent_developed),
            "recorded_loss_ratio": r(e.reported_loss_ratio),
            "ibnr_chain_ladder": r(e.ibnr, 0),
            "ibnr_bornhuetter_ferguson": r(e.bf_ibnr, 0),
            "ultimate_loss_ratio_bornhuetter_ferguson": r(e.bf_ultimate_loss_ratio),
        } for e in estimates.itertuples()],
        "development_factors": [{"from_age_months": int(f.age_months), "factor": r(f.factor),
                                 "cumulative_to_ultimate": r(f.cdf_to_ultimate)}
                                for f in factors.head(6).itertuples()],
        "expected_loss_ratio_used_by_bf": r(reserving.expected_loss_ratio(triangle)),
        "definitions": {
            "ibnr": "Incurred but not reported: expected further losses on claims that already happened "
                    "(late-reported claims plus growth on open claims).",
            "chain_ladder": "Recorded losses x cumulative development factor learned from older quarters.",
            "bornhuetter_ferguson": "Recorded losses + expected loss ratio x earned premium x share not yet "
                                    "developed; steadier for young quarters.",
        },
        "caveats": ["IBNR for the newest quarter is uncertain and best read as a range.",
                    "This book is mostly property and develops within ~9 months; liability lines take years."],
    }


if __name__ == "__main__":
    mcp.run()
