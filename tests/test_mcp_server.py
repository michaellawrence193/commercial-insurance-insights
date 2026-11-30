"""
Tests for the MCP server: the AI can't reach sensitive data, write anything
or read files, and its curated numbers match the dashboard's (same code,
same warehouse).
"""

import pytest
from mcp.server.mcpserver.exceptions import ToolError

import mcp_server as server


# --- Governance ------------------------------------------------------------
@pytest.mark.parametrize("table", ["raw.accounts", "staging.stg_accounts", "raw.policies",
                                   "intermediate.int_policies_validated"])
def test_ungoverned_layers_unreachable(table):
    with pytest.raises(ToolError):
        server.run_sql(f"select * from {table}")


def test_no_sensitive_columns_reachable():
    cols = {row[0] for row in server.run_sql("select column_name from information_schema.columns")["rows"]}
    assert not cols & {"owner_name", "owner_email", "owner_phone", "tax_id"}


@pytest.mark.parametrize("sql", [
    "drop table marts.fct_policies",
    "update marts.fct_policies set written_premium = 0",
    "select 1; drop table marts.fct_policies",
    "attach 'data/warehouse.duckdb' as w",
])
def test_only_single_select_allowed(sql):
    with pytest.raises(ToolError):
        server.run_sql(sql)


def test_cannot_read_files():
    with pytest.raises(ToolError):
        server.run_sql("select * from read_csv('data/raw/accounts.csv')")


def test_results_capped():
    result = server.run_sql("select * from marts.fct_policy_months")
    assert result["row_count"] == server.MAX_ROWS and result["truncated"]


# --- Curated tools ---------------------------------------------------------
def test_list_tables_documents_grain():
    tables = {t["table"]: t for t in server.list_tables()}
    assert "Grain" in tables["marts.fct_policies"]["description"]
    assert not any(name.startswith(("raw.", "staging.", "intermediate.")) for name in tables)


def test_book_summary_matches_warehouse(con):
    earned, incurred = con.execute("""
        select (select sum(earned_premium) from marts.fct_policy_months
                where month_start between '2025-10-01' and '2026-09-30'),
               (select sum(incurred_amount) from marts.fct_claims
                where loss_date between '2025-10-01' and '2026-09-30')
    """).fetchone()
    result = server.book_summary()["last_12_months (Oct 2025 - Sep 2026)"]
    assert result["loss_ratio"] == pytest.approx(float(incurred) / earned, abs=1e-4)


def test_industry_names_case_insensitive():
    assert server.book_summary("contractor")["scope"] == "contractor"


def test_unknown_industry_lists_valid_ones():
    with pytest.raises(ToolError, match="Restaurant"):
        server.book_summary("Bakery")


def test_pricing_what_if_bigger_increase_fewer_renewals():
    r = server.pricing_what_if(12)
    assert r["at_requested_increase"]["expected_renewals"] < r["at_standard_5pct"]["expected_renewals"]


def test_at_risk_renewals_sorted():
    rows = server.at_risk_renewals(days_ahead=90, limit=20)
    chances = [row["chance_of_renewing"] for row in rows]
    assert 0 < len(rows) <= 20 and chances == sorted(chances)


def test_claims_summary_totals_add_up():
    r = server.claims_summary()
    assert r["total_claims"] == sum(c["claims"] for c in r["by_cause"])


def test_loss_development_matches_reserving_module(con):
    import reserving
    query = lambda sql, params=None: con.execute(sql, params or []).df()
    expected = reserving.estimate_ultimates(reserving.load_triangle(query)).bf_ibnr.tail(8).sum()
    rows = server.loss_development(8)["by_accident_quarter"]
    assert len(rows) == 8
    assert sum(row["ibnr_bornhuetter_ferguson"] for row in rows) == pytest.approx(expected, abs=8)


def test_answer_key_not_exposed_to_the_ai():
    tables = {t["table"] for t in server.list_tables()}
    assert not any("true" in name or "planted" in name for name in tables)
