"""
metrics.py
----------
The book's headline metrics, defined ONCE. The dashboard and the MCP server
both call these functions, so "loss ratio" or "retention" can never mean
two different things in two places.

Every function takes `query`, a function that runs SQL and returns a
DataFrame, so it works against any connection to the warehouse.

Definitions (as of the data's "today", October 1, 2026):
    Policies in force  policies covering the last day of the month
    Earned premium     premium for coverage actually provided in the period
    Incurred losses    paid + reserves, for losses that HAPPENED in the period
    Loss ratio         incurred losses / earned premium, same period
                       ("accident period" basis: losses matched to when they occurred)
    Retention          renewed / (renewed + lapsed), for terms expiring in the period;
                       cancellations aren't renewal decisions, so they're excluded
"""

import pandas as pd

INDUSTRIES = ["Restaurant", "Retail store", "Office / professional", "Contractor",
              "Auto repair", "Salon / spa"]
LAST_MONTH = "2026-09-01"
WINDOW_START, WINDOW_END = "2025-10-01", "2026-09-30"           # last 12 months
PRIOR_START, PRIOR_END = "2024-10-01", "2025-09-30"             # the 12 months before

DEFINITIONS = {
    "policies_in_force": "Policies covering the last day of the month.",
    "earned_premium": "Premium for coverage actually provided in the period.",
    "loss_ratio": "Incurred losses (paid + reserves) for losses that occurred in the period, "
                  "divided by earned premium for the same period.",
    "retention": "Renewed / (renewed + lapsed) for terms expiring in the period; "
                 "cancellations are excluded.",
}


def industry_filter(industries: list[str] | None, column: str = "industry") -> str:
    """SQL condition for a list of industries. Names are checked against the known list,
    so nothing user-typed is ever pasted into SQL."""
    if not industries:
        return "true"
    unknown = set(industries) - set(INDUSTRIES)
    if unknown:
        raise ValueError(f"Unknown industry {sorted(unknown)}. Valid: {', '.join(INDUSTRIES)}")
    return f"{column} in ({', '.join(repr(i) for i in industries)})"


def period_kpis(query, industries, start: str, end: str) -> dict:
    where = industry_filter(industries)
    row = query(f"""
        select
            (select sum(earned_premium) from marts.fct_policy_months
             where {where} and month_start between '{start}' and '{end}')              as earned_premium,
            (select coalesce(sum(incurred_amount), 0) from marts.fct_claims
             where {where} and loss_date between '{start}' and '{end}')                as incurred_losses,
            (select count(*) from marts.fct_claims
             where {where} and loss_date between '{start}' and '{end}')                as claim_count,
            (select avg(case when policy_status = 'Renewed' then 1.0 else 0 end) from marts.fct_policies
             where {where} and policy_status in ('Renewed', 'Lapsed')
               and expiration_date between '{start}' and '{end}')                      as retention,
            (select count(*) from marts.fct_policy_months
             where {where} and in_force_at_month_end
               and month_start = date_trunc('month', date '{end}'))                    as policies_in_force
    """).iloc[0]
    earned = float(row.earned_premium or 0)
    return {
        "policies_in_force": int(row.policies_in_force),
        "earned_premium": earned,
        "incurred_losses": float(row.incurred_losses),
        "loss_ratio": float(row.incurred_losses) / earned if earned else None,
        "claim_count": int(row.claim_count),
        "retention": float(row.retention) if row.retention is not None else None,
    }


def book_kpis(query, industries=None) -> dict:
    """Last 12 months, with the 12 months before for comparison."""
    where = industry_filter(industries)
    open_claims = query(f"""
        select count(*) as n, coalesce(sum(reserve_amount), 0) as reserves
        from marts.fct_claims where {where} and claim_status = 'Open'
    """).iloc[0]
    return {
        "last_12_months": period_kpis(query, industries, WINDOW_START, WINDOW_END),
        "prior_12_months": period_kpis(query, industries, PRIOR_START, PRIOR_END),
        "open_claims": int(open_claims.n),
        "open_claim_reserves": float(open_claims.reserves),
    }


def monthly(query, industries=None) -> pd.DataFrame:
    """Earned premium, incurred losses and policies in force by month, plus a rolling
    12-month loss ratio (single months are too noisy to read)."""
    where = industry_filter(industries)
    df = query(f"""
        with premium as (
            select month_start, sum(earned_premium) as earned_premium,
                   sum(in_force_at_month_end::int) as policies_in_force
            from marts.fct_policy_months where {where} group by 1
        ),
        losses as (
            select date_trunc('month', loss_date) as month_start, sum(incurred_amount) as incurred_losses
            from marts.fct_claims where {where} group by 1
        )
        select p.month_start, p.earned_premium, p.policies_in_force,
               coalesce(l.incurred_losses, 0) as incurred_losses
        from premium p left join losses l using (month_start)
        order by 1
    """)
    df["incurred_losses"] = df.incurred_losses.astype(float)
    rolling = df.incurred_losses.rolling(12).sum() / df.earned_premium.rolling(12).sum()
    df["rolling_12m_loss_ratio"] = rolling
    return df


def by_industry(query, industries=None) -> pd.DataFrame:
    """Last-12-month metrics for each industry."""
    rows = [{"industry": i, **period_kpis(query, [i], WINDOW_START, WINDOW_END)}
            for i in (industries or INDUSTRIES)]
    return pd.DataFrame(rows).sort_values("loss_ratio", ascending=False)


def claims_by_cause(query, industries=None, start: str = WINDOW_START, end: str = WINDOW_END) -> pd.DataFrame:
    where = industry_filter(industries)
    return query(f"""
        select cause_of_loss,
               count(*)                         as claims,
               sum(incurred_amount)             as incurred_losses,
               avg(incurred_amount)             as avg_severity,
               avg(days_to_close)               as avg_days_to_close
        from marts.fct_claims
        where {where} and loss_date between '{start}' and '{end}'
        group by 1 order by incurred_losses desc
    """).astype({"incurred_losses": float, "avg_severity": float})
