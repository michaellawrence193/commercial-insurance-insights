"""
economics.py
------------
The money side of a renewal: what does each premium increase earn over the
next 12 months, once you count claims, commissions, and the cost of
replacing accounts that leave?

For every active policy with current premium P, an increase x leads to:

    RENEWS (probability p, from the retention model)
        premium P x (1 + x), minus commission and expenses on it,
        minus expected claims:     E[loss ratio] x P x (1 + loss trend)
        (claims don't go up because the price did -- but they do go up
        every year with inflation in repair, medical and legal costs)

    LEAVES (probability 1 - p)
        the agency wins a similar replacement account after a few months,
        at a higher new-business commission, with the higher loss ratio
        new accounts run, minus the cost of winning it (underwriting,
        inspection, marketing)

    Expected 12-month underwriting profit = p x RENEWS + (1 - p) x LEAVES

The insurance twist: an account's EXPECTED LOSS RATIO decides whether keeping
it is worth much at all. We estimate it with CREDIBILITY WEIGHTING, a
standard actuarial method: blend the account's own loss history with its
industry's average, trusting its own history more the longer it is.

    expected loss ratio = Z x account's loss ratio + (1 - Z) x industry loss ratio
    Z = years of history / (years of history + CREDIBILITY_YEARS)

The BREAK-EVEN increase is where expected profit peaks. It's lower for
profitable accounts (losing them is costly) and higher for unprofitable ones.

Used by both the dashboard and the MCP server, so their numbers always match.
"""

import numpy as np
import pandas as pd

HORIZON_MONTHS = 12
OFFER_GRID = np.round(np.arange(0.0, 0.2001, 0.005), 3)      # 0% to 20% in half-point steps

# Assumptions -- stated openly because they drive the answer
EXPENSE_RATIO = 0.10        # admin, underwriting and overhead as a share of premium (excl. commission)
CREDIBILITY_YEARS = 5       # years of history at which an account's own record gets 50% weight
MONTHS_TO_REPLACE = 3       # the data doesn't link replacements to lost accounts, so this is assumed
LOSS_TREND = 0.05           # claim costs rise each year (repairs, medical bills, lawsuits)

RISK_TIERS = [               # by expected loss ratio
    ("Profitable (under 45%)", 0.0, 0.45),
    ("Average (45-70%)", 0.45, 0.70),
    ("Unprofitable (over 70%)", 0.70, np.inf),
]

ACTIVE_POLICIES_SQL = """
    with history as (
        -- Each account's own record, across all its terms so far
        select account_id,
               sum(incurred_losses)  as incurred_to_date,
               sum(earned_premium)   as earned_to_date,
               sum(date_diff('day', effective_date,
                       least(coverage_end_date, date '2026-09-30')) + 1) / 365.0 as years_of_history
        from marts.fct_policies
        group by 1
    ),
    industry as (
        select industry, sum(incurred_losses) / sum(earned_premium) as industry_loss_ratio
        from marts.fct_policies group by 1
    ),
    new_business as (
        -- How much worse new accounts run than the book overall
        select (sum(incurred_losses) filter (where not is_renewal)
                  / sum(earned_premium) filter (where not is_renewal))
             / (sum(incurred_losses) / sum(earned_premium)) as new_business_factor
        from marts.fct_policies
    ),
    acquisition as (
        select avg(total) as avg_acquisition_cost
        from (select policy_id, sum(amount) as total
              from intermediate.int_acquisition_costs_validated
              where dq_issue is null group by 1)
    )
    select
        f.*,
        g.renewal_commission_pct,
        g.new_business_commission_pct,
        h.incurred_to_date,
        h.earned_to_date,
        h.years_of_history,
        i.industry_loss_ratio,
        nb.new_business_factor,
        acq.avg_acquisition_cost
    from ml.policy_renewal_features f
    join marts.dim_agencies g using (agency_id)
    join history h using (account_id)
    join industry i using (industry)
    cross join new_business nb
    cross join acquisition acq
    where f.renewed is null
"""


def load_active_policies(query, agency_id: str | None = None) -> pd.DataFrame:
    """query: a function that takes SQL (and optional params) and returns a DataFrame."""
    sql = ACTIVE_POLICIES_SQL + (" and f.agency_id = ?" if agency_id else "")
    df = query(sql, [agency_id]) if agency_id else query(sql)
    numeric = ["written_premium", "incurred_losses", "renewal_commission_pct", "new_business_commission_pct",
               "incurred_to_date", "earned_to_date", "years_of_history", "industry_loss_ratio",
               "new_business_factor", "avg_acquisition_cost"]
    df[numeric] = df[numeric].astype(float)
    df[["is_first_term", "had_slow_claim"]] = df[["is_first_term", "had_slow_claim"]].astype(int)

    # Credibility-weighted expected loss ratio
    own_loss_ratio = (df.incurred_to_date / df.earned_to_date).fillna(df.industry_loss_ratio)
    df["credibility"] = df.years_of_history / (df.years_of_history + CREDIBILITY_YEARS)
    df["expected_loss_ratio"] = df.credibility * own_loss_ratio + (1 - df.credibility) * df.industry_loss_ratio
    df["risk_tier"] = pd.cut(df.expected_loss_ratio, bins=[t[1] for t in RISK_TIERS] + [np.inf],
                             labels=[t[0] for t in RISK_TIERS], right=False).astype(str)
    return df


def renewal_probability(policies, model, feature_columns, offer) -> np.ndarray:
    """offer: one increase for everyone, or an array with one per policy."""
    return model.predict_proba(policies.assign(renewal_offer_pct=offer)[feature_columns])[:, 1]


def offer_economics(policies: pd.DataFrame, model, feature_columns: list[str], offer) -> dict:
    """Expected 12-month outcome if `policies` are offered `offer` (0.05 = 5%)."""
    p = renewal_probability(policies, model, feature_columns, offer)
    premium = policies.written_premium

    renew_premium = premium * (1 + offer)
    renew_profit = (renew_premium * (1 - policies.renewal_commission_pct - EXPENSE_RATIO)
                    - policies.expected_loss_ratio * premium * (1 + LOSS_TREND))

    months_covered = (HORIZON_MONTHS - MONTHS_TO_REPLACE) / HORIZON_MONTHS
    new_loss_ratio = policies.industry_loss_ratio * policies.new_business_factor * (1 + LOSS_TREND)
    replace_profit = (premium * (1 - policies.new_business_commission_pct - EXPENSE_RATIO - new_loss_ratio)
                      * months_covered - policies.avg_acquisition_cost)

    return {
        "offer": offer if np.isscalar(offer) else None,
        "policies": len(policies),
        "expected_renewals": float(p.sum()),
        "expected_lapses": float((1 - p).sum()),
        "premium_from_renewals": float((p * renew_premium).sum()),
        "profit_from_renewals": float((p * renew_profit).sum()),
        "profit_from_replacements": float(((1 - p) * replace_profit).sum()),
        "acquisition_costs": float(((1 - p) * policies.avg_acquisition_cost).sum()),
        "expected_profit": float((p * renew_profit + (1 - p) * replace_profit).sum()),
    }


def offer_curve(policies: pd.DataFrame, model, feature_columns: list[str]) -> pd.DataFrame:
    """Expected 12-month outcome at every increase from 0% to 20%."""
    return pd.DataFrame([offer_economics(policies, model, feature_columns, o) for o in OFFER_GRID])


def break_even_offer(curve: pd.DataFrame) -> float:
    """The increase with the highest expected profit: where one more point stops paying
    for the accounts it drives away."""
    return float(curve.loc[curve.expected_profit.idxmax(), "offer"])


def tiered_pricing(policies: pd.DataFrame, model, feature_columns: list[str]) -> pd.DataFrame:
    """The best increase for each risk tier, and what it earns versus a flat increase."""
    rows = []
    for tier, _, _ in RISK_TIERS:
        group = policies[policies.risk_tier == tier]
        if group.empty:
            continue
        curve = offer_curve(group, model, feature_columns)
        best = break_even_offer(curve)
        rows.append({
            "risk_tier": tier,
            "policies": len(group),
            "avg_expected_loss_ratio": float(group.expected_loss_ratio.mean()),
            "break_even_offer": best,
            "expected_profit_at_best": float(curve.expected_profit.max()),
        })
    return pd.DataFrame(rows)
