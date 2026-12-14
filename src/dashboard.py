"""
dashboard.py
------------
An interactive dashboard for Keystone Mutual's small-business book:
premium, loss ratio and retention; renewal pricing with break-even
increases by risk tier; claims; and data quality.

Run from the project root:
    streamlit run src/dashboard.py

On a fresh deploy (e.g. Streamlit Community Cloud) the app builds the
warehouse and trains the model itself first. The fixed random seed makes
that reproducible: the same book everywhere.
"""

from pathlib import Path

import altair as alt
import duckdb
import joblib
import pandas as pd
import streamlit as st

import build_models
import economics
import generate_data
import metrics
import reserving
import train_model

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"
MODEL_INPUTS = train_model.NUMERIC_FEATURES + train_model.CATEGORICAL_FEATURES
AS_OF = pd.Timestamp("2026-10-01")
STANDARD_OFFER = train_model.STANDARD_OFFER

# Validated palette: one blue for all single-series charts
BLUE = "#2a78d6"

st.set_page_config(page_title="Keystone Insurance Insights", page_icon="🛡️", layout="wide")


# ---------------------------------------------------------------------------
# Data access
# ---------------------------------------------------------------------------
REQUIRED_TABLES = ["marts.fct_policy_months", "marts.agg_loss_development",
                   "ml.policy_renewal_features", "ml.retention_scores"]


def warehouse_is_current() -> bool:
    if not DB_PATH.exists() or not train_model.MODEL_PATH.exists():
        return False
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        existing = {f"{s}.{t}" for s, t in con.execute(
            "select table_schema, table_name from information_schema.tables").fetchall()}
    return all(t in existing for t in REQUIRED_TABLES)


@st.cache_resource(show_spinner="Building the warehouse and training the model (first run only)...")
def ensure_pipeline() -> bool:
    if not warehouse_is_current():
        generate_data.main()
        build_models.main()
        train_model.main()
    return True


@st.cache_data
def query(sql: str, params: tuple | None = None) -> pd.DataFrame:
    with duckdb.connect(str(DB_PATH), read_only=True) as con:
        return con.execute(sql, list(params or [])).df()


def q(sql, params=None):
    """Adapter so the shared metrics/economics modules can use the cached query."""
    return query(sql, tuple(params) if params else None)


@st.cache_resource
def load_model():
    return joblib.load(train_model.MODEL_PATH)


def money(v: float) -> str:
    """Dollar text for Markdown ('\\$' stops Streamlit reading '$...$' as math)."""
    sign = "-" if v < 0 else ""
    return f"{sign}\\${abs(v):,.0f}"


def line_chart(df, x, y, y_title, y_format, zero=False):
    base = alt.Chart(df).encode(x=alt.X(f"{x}:T", title=None))
    line = base.mark_line(color=BLUE, strokeWidth=2).encode(
        y=alt.Y(f"{y}:Q", title=y_title, scale=alt.Scale(zero=zero), axis=alt.Axis(format=y_format)))
    hover = base.mark_point(size=150, opacity=0).encode(
        y=f"{y}:Q",
        tooltip=[alt.Tooltip(f"{x}:T", title="Month", format="%b %Y"),
                 alt.Tooltip(f"{y}:Q", title=y_title, format=y_format)])
    return (line + hover).properties(height=260)


# ---------------------------------------------------------------------------
# Layout
# ---------------------------------------------------------------------------
ensure_pipeline()

st.title("Keystone Mutual: Small-Business Insurance")
st.caption(f"Fictional Business Owner's Policy book sold through 12 independent agencies · "
           f"data as of {AS_OF:%B} {AS_OF.day}, {AS_OF.year}")

picked = st.multiselect("Industries", options=metrics.INDUSTRIES, default=metrics.INDUSTRIES)
if not picked:
    st.info("Select at least one industry.")
    st.stop()

tab_book, tab_pricing, tab_claims, tab_development, tab_quality = st.tabs(
    ["Book overview", "Renewal pricing", "Claims", "Loss development", "Data quality"])

# ---------------------------------------------------------------------------
# Tab 1: Book overview
# ---------------------------------------------------------------------------
with tab_book:
    kpis = metrics.book_kpis(q, picked)
    now, before = kpis["last_12_months"], kpis["prior_12_months"]

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric("Policies in force", f"{now['policies_in_force']:,}",
              f"{now['policies_in_force'] - before['policies_in_force']:+,} vs. a year ago")
    c2.metric("Earned premium, 12 mo.", f"${now['earned_premium'] / 1e6:,.2f}M",
              f"{now['earned_premium'] / before['earned_premium'] - 1:+.1%} vs. prior 12 mo.")
    c3.metric("Loss ratio, 12 mo.", f"{now['loss_ratio']:.1%}",
              f"{(now['loss_ratio'] - before['loss_ratio']) * 100:+.1f} pts", delta_color="inverse",
              help=metrics.DEFINITIONS["loss_ratio"])
    c4.metric("Combined ratio, 12 mo.", f"{now['combined_ratio']:.1%}",
              f"{(now['combined_ratio'] - before['combined_ratio']) * 100:+.1f} pts", delta_color="inverse",
              help=metrics.DEFINITIONS["combined_ratio"] + " " + metrics.DEFINITIONS["expense_ratio"])
    c5.metric("Retention, 12 mo.", f"{now['retention']:.1%}",
              f"{(now['retention'] - before['retention']) * 100:+.1f} pts",
              help=metrics.DEFINITIONS["retention"])

    st.markdown(
        f"**Where each premium dollar went** (last 12 months): {now['loss_ratio'] * 100:.0f}¢ to claims, "
        f"{now['commission'] / now['earned_premium'] * 100:.0f}¢ to agency commission, "
        f"{now['acquisition_costs'] / now['earned_premium'] * 100:.0f}¢ to winning new accounts, "
        f"{metrics.OTHER_EXPENSE_RATIO * 100:.0f}¢ to other operating costs (assumed), leaving "
        f"**{(1 - now['combined_ratio']) * 100:.0f}¢ of underwriting profit**.")
    st.caption("Recent loss ratios are **immature**: some recent losses haven't been reported yet, and "
               "open claims may need more money. The **Loss development** tab estimates how much "
               "(for the whole book; industry filters don't apply there).")

    monthly = metrics.monthly(q, picked)
    left, right = st.columns(2)
    with left:
        st.subheader("Earned premium by month")
        st.altair_chart(line_chart(monthly, "month_start", "earned_premium", "Earned premium", "$,.0f", zero=True),
                        width="stretch")
    with right:
        st.subheader("Loss ratio, rolling 12 months")
        st.altair_chart(line_chart(monthly.dropna(subset=["rolling_12m_loss_ratio"]),
                                   "month_start", "rolling_12m_loss_ratio", "Loss ratio", ".0%"),
                        width="stretch")
        st.caption("Each point covers the 12 months ending that month; single months are too noisy to read.")

    st.subheader("By industry, last 12 months")
    st.dataframe(
        metrics.by_industry(q, picked)[["industry", "policies_in_force", "earned_premium",
                                        "loss_ratio", "expense_ratio", "combined_ratio", "claim_count",
                                        "retention"]],
        hide_index=True, width="stretch",
        column_config={
            "industry": "Industry",
            "policies_in_force": "Policies in force",
            "earned_premium": st.column_config.NumberColumn("Earned premium", format="dollar"),
            "loss_ratio": st.column_config.ProgressColumn("Loss ratio", format="percent", min_value=0, max_value=1),
            "expense_ratio": st.column_config.NumberColumn("Expense ratio", format="percent"),
            "combined_ratio": st.column_config.NumberColumn("Combined ratio", format="percent"),
            "claim_count": "Claims",
            "retention": st.column_config.NumberColumn("Retention", format="percent"),
        })
    st.caption("Expense ratios run highest where premiums are smallest: winning an office account costs "
               "about the same as winning a restaurant, but brings in far less premium.")

# ---------------------------------------------------------------------------
# Tab 2: Renewal pricing
# ---------------------------------------------------------------------------
with tab_pricing:
    st.markdown(
        "Every active policy is scored by a retention model trained on past renewals, and priced with "
        "its **expected loss ratio**: its own claims history blended with its industry's, trusting its own "
        "record more the longer it is (credibility weighting). Move the slider to see what a premium "
        "increase earns over the next 12 months."
    )
    model = load_model()
    policies = economics.load_active_policies(q)
    policies = policies[policies.industry.isin(picked)].copy()

    offer_pct = st.slider("Renewal increase offered to every account (%)", 0.0, 20.0,
                          STANDARD_OFFER * 100, 0.5, help="5% is the typical market-wide increase.")
    offer = offer_pct / 100
    result = economics.offer_economics(policies, model, MODEL_INPUTS, offer)
    standard = economics.offer_economics(policies, model, MODEL_INPUTS, STANDARD_OFFER)
    at_standard = abs(offer - STANDARD_OFFER) < 1e-9

    c1, c2, c3 = st.columns(3)
    c1.metric("Expected renewals", f"{result['expected_renewals']:,.0f} of {result['policies']:,}",
              None if at_standard else f"{result['expected_renewals'] - standard['expected_renewals']:+.0f} vs. 5%")
    c2.metric("Expected lapses", f"{result['expected_lapses']:,.0f}",
              None if at_standard else f"{result['expected_lapses'] - standard['expected_lapses']:+.0f} vs. 5%",
              delta_color="inverse")
    c3.metric("Expected profit, next 12 months", f"${result['expected_profit'] / 1e3:,.0f}K",
              None if at_standard else f"{result['expected_profit'] - standard['expected_profit']:+,.0f} vs. 5%")

    st.subheader("Break-even: which increase earns the most?")
    curve = economics.offer_curve(policies, model, MODEL_INPUTS)
    best = economics.break_even_offer(curve)
    curve = curve.assign(offer_pct=curve.offer * 100, profit_k=curve.expected_profit / 1e3)

    left, right = st.columns([3, 2])
    with left:
        base = alt.Chart(curve).encode(
            x=alt.X("offer_pct:Q", title="Renewal increase offered (%)", scale=alt.Scale(domain=[0, 20])))
        line = base.mark_line(color=BLUE, strokeWidth=2).encode(
            y=alt.Y("profit_k:Q", title="Expected profit, next 12 months",
                    scale=alt.Scale(zero=False), axis=alt.Axis(format="$,.0f", labelExpr="datum.label + 'K'")))
        hover = base.mark_point(size=150, opacity=0).encode(
            y="profit_k:Q",
            tooltip=[alt.Tooltip("offer_pct:Q", title="Increase (%)", format=".1f"),
                     alt.Tooltip("expected_profit:Q", title="Expected profit", format="$,.0f"),
                     alt.Tooltip("expected_lapses:Q", title="Expected lapses", format=",.0f")])
        peak = alt.Chart(curve[curve.offer == best]).mark_point(
            size=110, filled=True, color=BLUE, stroke="white", strokeWidth=2).encode(x="offer_pct:Q", y="profit_k:Q")
        peak_label = peak.mark_text(dy=-14, color="gray").encode(text=alt.value(f"Peak: {best:.1%}"))
        rule = alt.Chart(pd.DataFrame({"offer_pct": [offer_pct]})).mark_rule(
            color="gray", strokeDash=[4, 4]).encode(x="offer_pct:Q")
        st.altair_chart((rule + line + hover + peak + peak_label).properties(height=280), width="stretch")
        st.caption("Dashed line: the increase selected above.")

    with right:
        breakdown = pd.DataFrame({
            "": ["Profit from accounts that renew", "Profit from replacement accounts",
                 "Expected profit"],
            "Next 12 months": [result["profit_from_renewals"], result["profit_from_replacements"],
                               result["expected_profit"]],
        })
        breakdown["Next 12 months"] = breakdown["Next 12 months"].map(
            lambda v: f"-${-v:,.0f}" if v < 0 else f"${v:,.0f}")
        st.markdown(f"**At a {offer:.1%} increase:**")
        st.dataframe(breakdown, hide_index=True, width="stretch")
        st.markdown(
            f"Replacement accounts lose money in their first year: a higher agency commission, "
            f"more claims, and about {money(policies.avg_acquisition_cost.iloc[0])} to win each one. "
            f"So every lapse costs, and for the book as a whole profit peaks at **{best:.1%}**.")

    st.subheader("Break-even by risk tier")
    tiers = economics.tiered_pricing(policies, model, MODEL_INPUTS)
    flat_best = curve.expected_profit.max()
    t1, t2 = st.columns([3, 2])
    with t1:
        st.dataframe(
            tiers, hide_index=True, width="stretch",
            column_config={
                "risk_tier": "Risk tier (expected loss ratio)",
                "policies": "Policies",
                "avg_expected_loss_ratio": st.column_config.NumberColumn("Avg. expected loss ratio", format="percent"),
                "break_even_offer": st.column_config.NumberColumn("Break-even increase", format="percent"),
                "expected_profit_at_best": st.column_config.NumberColumn("Expected profit at break-even",
                                                                         format="dollar"),
            })
    with t2:
        gain = tiers.expected_profit_at_best.sum() - flat_best
        st.metric("Pricing by tier vs. the best single increase", f"{'+' if gain >= 0 else '-'}${abs(gain):,.0f} a year")
        if (tiers.expected_profit_at_best < 0).any():
            st.markdown("Some tiers **lose money at every increase up to 20%**. For those accounts, the real "
                        "options are re-underwriting (a higher deductible, loss-control requirements) or "
                        "non-renewal, not just a bigger price.")

    st.subheader("Renewals in the next 90 days, highest risk of lapsing first")
    upcoming = policies[pd.to_datetime(policies.expiration_date) < AS_OF + pd.Timedelta(days=90)].copy()
    upcoming["p_renew"] = economics.renewal_probability(upcoming, model, MODEL_INPUTS, offer)
    st.dataframe(
        upcoming.sort_values("p_renew")[["policy_id", "industry", "expiration_date", "written_premium",
                                         "claim_count", "expected_loss_ratio", "risk_tier", "p_renew"]],
        hide_index=True, width="stretch", height=320,
        column_config={
            "policy_id": "Policy",
            "industry": "Industry",
            "expiration_date": st.column_config.DateColumn("Expires", format="MMM D, YYYY"),
            "written_premium": st.column_config.NumberColumn("Premium", format="dollar"),
            "claim_count": "Claims this term",
            "expected_loss_ratio": st.column_config.NumberColumn("Expected loss ratio", format="percent"),
            "risk_tier": "Risk tier",
            "p_renew": st.column_config.ProgressColumn("Chance of renewing", format="percent",
                                                       min_value=0, max_value=1),
        })

    st.caption(
        f"Assumptions: {economics.EXPENSE_RATIO:.0%} expense ratio, {economics.LOSS_TREND:.0%} yearly rise in "
        f"claim costs, {economics.MONTHS_TO_REPLACE} months to replace a lost account, 12-month horizon. "
        "The retention model shows association, not proof of cause. Real renewal pricing follows rating "
        "plans filed with each state, and several states restrict pricing based on how likely a customer "
        "is to renew, so tiers here are based on claims experience (experience rating).")

# ---------------------------------------------------------------------------
# Tab 3: Claims
# ---------------------------------------------------------------------------
with tab_claims:
    st.markdown("Claims for losses that occurred in the last 12 months. **Incurred** = paid so far + "
                "reserves (the estimate of what's still owed on open claims).")
    causes = metrics.claims_by_cause(q, picked)
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Claims", f"{int(causes.claims.sum()):,}")
    c2.metric("Incurred losses", f"${causes.incurred_losses.sum() / 1e6:,.2f}M")
    c3.metric("Average claim", f"${causes.incurred_losses.sum() / max(causes.claims.sum(), 1):,.0f}")
    c4.metric("Open claims", f"{kpis['open_claims']:,}",
              help=f"Reserves on open claims: ${kpis['open_claim_reserves']:,.0f}")

    left, right = st.columns([2, 3])
    with left:
        st.subheader("Incurred losses by cause")
        bars = alt.Chart(causes).mark_bar(color=BLUE, cornerRadiusEnd=4, size=22).encode(
            y=alt.Y("cause_of_loss:N", sort="-x", title=None, axis=alt.Axis(labelLimit=200)),
            x=alt.X("incurred_losses:Q", title="Incurred losses", axis=alt.Axis(format="$,.0f")),
            tooltip=[alt.Tooltip("cause_of_loss:N", title="Cause"),
                     alt.Tooltip("incurred_losses:Q", title="Incurred", format="$,.0f"),
                     alt.Tooltip("claims:Q", title="Claims")])
        values = bars.mark_text(align="left", dx=4, color="gray").encode(
            text=alt.Text("incurred_losses:Q", format="$,.0f"))
        st.altair_chart((bars + values).properties(height=260), width="stretch")
    with right:
        st.subheader("Frequency, severity and speed")
        st.dataframe(
            causes, hide_index=True, width="stretch",
            column_config={
                "cause_of_loss": "Cause",
                "claims": "Claims",
                "incurred_losses": st.column_config.NumberColumn("Incurred", format="dollar"),
                "avg_severity": st.column_config.NumberColumn("Average claim", format="dollar"),
                "avg_days_to_close": st.column_config.NumberColumn("Days to close", format="%.0f"),
            })
        st.caption("Injury claims take about twice as long to close: liability takes longer to settle, and "
                   "slow claims make an account less likely to renew.")

# ---------------------------------------------------------------------------
# Tab 4: Loss development
# ---------------------------------------------------------------------------
with tab_development:
    st.markdown(
        "A quarter's losses keep changing after it ends: late claims get reported, and open claims are "
        "re-estimated. The **triangle** below shows what each accident quarter's loss ratio looked like at "
        "each age. Older quarters show how much losses typically grow, which is used to estimate what newer "
        "quarters will **ultimately** cost. The gap is **IBNR** (incurred but not reported). "
        "Covers the whole book."
    )
    triangle = reserving.load_triangle(q)
    estimates = reserving.estimate_ultimates(triangle)
    factors = reserving.development_factors(triangle)
    truth = reserving.true_ultimates(q)
    last4 = estimates.tail(4)
    ep4 = last4.earned_premium.sum()

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("IBNR estimate (Bornhuetter-Ferguson)", f"${estimates.bf_ibnr.sum():,.0f}",
              help="Expected further losses on claims that already happened: late-reported claims plus "
                   "growth on open claims.")
    c2.metric("Loss ratio, last 4 quarters: recorded", f"{last4.incurred.sum() / ep4:.1%}")
    c3.metric("...estimated ultimate", f"{last4.bf_ultimate.sum() / ep4:.1%}",
              f"+{(last4.bf_ultimate.sum() - last4.incurred.sum()) / ep4 * 100:.1f} pts for IBNR",
              delta_color="off")
    c4.metric("Newest quarter, % developed", f"{estimates.percent_developed.iloc[-1]:.0%}",
              help="Share of its eventual losses the newest quarter has already recorded, based on how "
                   "older quarters developed.")

    st.subheader("Loss ratio triangle")
    grid = reserving.to_grid(triangle.assign(lr=triangle.incurred / triangle.earned_premium), "lr")
    shown_ages = [a for a in grid.columns if a <= 24]
    grid = grid[shown_ages].iloc[::-1].astype(float)
    grid.columns = [f"{a} mo" for a in shown_ages]
    grid.index.name = "Accident quarter"
    # Format as text so cells that don't exist yet show as blank
    st.dataframe(grid.map(lambda v: "" if pd.isna(v) else f"{v:.1%}"), width="stretch", height=360)
    early = factors.set_index("age_months")
    st.caption(
        f"Rows: the quarter when losses happened, newest first. Columns: months since the quarter began "
        f"(ages over 24 months are fully developed and not shown). Typical growth: x{early.factor[3]:.3f} "
        f"from 3 to 6 months, x{early.factor[6]:.3f} from 6 to 9, then flat. This book is mostly property, "
        f"which reports and settles quickly; general liability claims can develop for years."
    )

    st.subheader("How quickly losses develop")
    curve = factors[factors.age_months <= 24].assign(percent_developed=lambda d: 1 / d.cdf_to_ultimate)
    base = alt.Chart(curve).encode(x=alt.X("age_months:Q", title="Months since the quarter began",
                                           scale=alt.Scale(domain=[3, 24]), axis=alt.Axis(values=list(range(3, 25, 3)))))
    line = base.mark_line(color=BLUE, strokeWidth=2, point=alt.OverlayMarkDef(size=60, color=BLUE)).encode(
        y=alt.Y("percent_developed:Q", title="Share of final losses recorded", axis=alt.Axis(format=".0%"),
                scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("age_months:Q", title="Months"),
                 alt.Tooltip("percent_developed:Q", title="Share recorded", format=".1%")])
    st.altair_chart(line.properties(height=240), width="stretch")
    st.caption(f"At 3 months a quarter has typically recorded {curve.percent_developed.iloc[0]:.0%} of its "
               f"final losses; by 9 months, essentially all of it.")

    if truth is not None:
        with st.expander("How good are the estimates? (checked against the simulation's true answer)"):
            check = reserving.compare_to_truth(estimates, truth).tail(4)
            check["quarter"] = check.accident_quarter.dt.to_period("Q").astype(str)
            st.dataframe(
                check[["quarter", "incurred", "ibnr", "bf_ibnr", "true_ibnr"]], hide_index=True, width="stretch",
                column_config={
                    "quarter": "Accident quarter",
                    "incurred": st.column_config.NumberColumn("Recorded today", format="dollar"),
                    "ibnr": st.column_config.NumberColumn("IBNR: chain ladder", format="dollar"),
                    "bf_ibnr": st.column_config.NumberColumn("IBNR: Bornhuetter-Ferguson", format="dollar"),
                    "true_ibnr": st.column_config.NumberColumn("IBNR: true", format="dollar"),
                })
            st.markdown(
                "Real insurers only learn the true answer years later; a simulation knows it now. Both methods "
                "**underestimate the newest quarter**, which had a few unusually large late claims. "
                "Bornhuetter-Ferguson gets closer because it leans on the expected loss ratio instead of "
                "the newest quarter's thin record. IBNR for the newest quarter is best read as a range.")

# ---------------------------------------------------------------------------
# Tab 5: Data quality
# ---------------------------------------------------------------------------
with tab_quality:
    st.markdown("Source data is checked on every build. Records that fail a business rule are "
                "**quarantined with a reason** rather than silently dropped, so the source-system owner "
                "has a worklist to fix.")
    counts = query("""
        select
            (select count(*) from raw.policies)          as raw_policies,
            (select count(*) from staging.stg_policies)  as staged_policies,
            (select count(*) from marts.fct_policies)    as mart_policies,
            (select count(*) from raw.claims)            as raw_claims,
            (select count(*) from marts.fct_claims)      as mart_claims
    """).iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Policies received", f"{counts.raw_policies:,}")
    c2.metric("Duplicates removed", f"{counts.raw_policies - counts.staged_policies:,}")
    c3.metric("Policies used in reporting", f"{counts.mart_policies:,}")
    c4.metric("Claims used in reporting", f"{counts.mart_claims:,} of {counts.raw_claims:,}")

    st.subheader("Quarantined records")
    st.dataframe(query("select * from audit.rejected_records order by source_table, dq_issue, record_id"),
                 hide_index=True, width="stretch",
                 column_config={"source_table": "Table", "record_id": "Record", "dq_issue": "Reason"})

    st.subheader("Known limitations")
    st.markdown(
        "- **Recent periods are immature.** Losses not yet reported (IBNR) aren't in the data, so recent loss "
        "ratios will rise as claims come in.\n"
        "- **Cancelled policies show their full written premium;** earned premium stops at the cancel date.\n"
        "- **Monthly figures start in January 2022,** though some policies began in 2021.\n"
        "- **Retention predictions are modest** (test AUC ≈ 0.62, near the 0.63 best possible). Use them to "
        "prioritize, not to predict any one account.")
