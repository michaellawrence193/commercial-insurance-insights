"""
reserving.py
------------
Estimates what each accident quarter's losses will ULTIMATELY cost, using the
chain-ladder method -- the standard first technique actuaries use.

The problem: a recent quarter's reported losses are incomplete. Some claims
haven't been reported yet, and open claims' estimates will change. The
difference between what a quarter will finally cost and what's recorded
today is IBNR ("incurred but not reported", used broadly here to include
development on known claims).

The chain ladder learns from older quarters how much losses typically grow
from one age to the next:

    development factor (age 3 -> 6) = total incurred at 6 months
                                      / total incurred at 3 months,
                                      across quarters observed at both ages

Multiplying the factors from a quarter's current age onward gives a
"cumulative development factor" (CDF). Then:

    ultimate losses = losses recorded today x CDF
    IBNR            = ultimate losses - losses recorded today

The chain ladder's weakness is the youngest quarters: it multiplies whatever
is recorded so far, so a quiet start (or one late large claim) throws it
off. The BORNHUETTER-FERGUSON method fixes this by trusting an EXPECTED loss
ratio for the part that hasn't developed yet:

    BF ultimate = losses recorded today
                + expected loss ratio x earned premium x (1 - 1 / CDF)

For mature quarters (CDF near 1) the two methods agree; for young ones, BF
is steadier. The expected loss ratio here is the average of fully developed
quarters.

Because the data is simulated, we also know the TRUE ultimate cost of every
quarter (data/raw/_true_ultimate_losses.csv), so the estimate can be checked
against reality -- something no real insurer gets to do until years later.
"""

from pathlib import Path

import numpy as np
import pandas as pd

TRUTH_PATH = Path(__file__).resolve().parent.parent / "data" / "raw" / "_true_ultimate_losses.csv"


def load_triangle(query) -> pd.DataFrame:
    """The development data in long form: one row per accident quarter and age."""
    df = query("select * from marts.agg_loss_development order by accident_quarter, age_months")
    df["accident_quarter"] = pd.to_datetime(df.accident_quarter)
    for col in ["incurred", "cumulative_paid", "earned_premium"]:
        df[col] = df[col].astype(float)
    return df


def to_grid(triangle: pd.DataFrame, value: str = "incurred") -> pd.DataFrame:
    """Pivot to the familiar triangle shape: accident quarters down, ages across."""
    grid = triangle.pivot(index="accident_quarter", columns="age_months", values=value)
    grid.index = grid.index.to_period("Q").astype(str)
    return grid


def development_factors(triangle: pd.DataFrame) -> pd.DataFrame:
    """Volume-weighted age-to-age factors, and the cumulative factor to ultimate from each age.
    Beyond the oldest age observed, losses are assumed fully developed (tail factor 1.0)."""
    grid = triangle.pivot(index="accident_quarter", columns="age_months", values="incurred")
    ages = list(grid.columns)
    rows = []
    for age, next_age in zip(ages, ages[1:]):
        both = grid[[age, next_age]].dropna()
        factor = both[next_age].sum() / both[age].sum() if both[age].sum() else 1.0
        rows.append({"age_months": age, "to_age": next_age, "factor": factor, "quarters_used": len(both)})
    rows.append({"age_months": ages[-1], "to_age": None, "factor": 1.0, "quarters_used": 0})   # tail
    factors = pd.DataFrame(rows)
    # Cumulative factor to ultimate = product of this age's factor and every later one
    factors["cdf_to_ultimate"] = factors.factor[::-1].cumprod()[::-1].values
    return factors


MATURE_AGE_MONTHS = 12     # quarters at least this old count as developed for the expected loss ratio


def expected_loss_ratio(triangle: pd.DataFrame) -> float:
    """Average loss ratio of developed quarters (premium-weighted): the BF method's prior."""
    latest = triangle.sort_values("age_months").groupby("accident_quarter").tail(1)
    mature = latest[latest.age_months >= MATURE_AGE_MONTHS]
    return float(mature.incurred.sum() / mature.earned_premium.sum())


def estimate_ultimates(triangle: pd.DataFrame) -> pd.DataFrame:
    """For each accident quarter: losses recorded today, and ultimate losses, IBNR and loss
    ratio by both the chain-ladder and Bornhuetter-Ferguson methods."""
    factors = development_factors(triangle).set_index("age_months")
    latest = triangle.sort_values("age_months").groupby("accident_quarter").tail(1).copy()
    latest["cdf_to_ultimate"] = latest.age_months.map(factors.cdf_to_ultimate)
    latest["percent_developed"] = 1 / latest.cdf_to_ultimate
    latest["reported_loss_ratio"] = latest.incurred / latest.earned_premium

    # Chain ladder
    latest["ultimate"] = latest.incurred * latest.cdf_to_ultimate
    latest["ibnr"] = latest.ultimate - latest.incurred
    latest["ultimate_loss_ratio"] = latest.ultimate / latest.earned_premium

    # Bornhuetter-Ferguson
    elr = expected_loss_ratio(triangle)
    latest["bf_ibnr"] = elr * latest.earned_premium * (1 - latest.percent_developed)
    latest["bf_ultimate"] = latest.incurred + latest.bf_ibnr
    latest["bf_ultimate_loss_ratio"] = latest.bf_ultimate / latest.earned_premium

    return latest[["accident_quarter", "age_months", "earned_premium", "incurred", "cdf_to_ultimate",
                   "percent_developed", "reported_loss_ratio", "ultimate", "ibnr", "ultimate_loss_ratio",
                   "bf_ultimate", "bf_ibnr", "bf_ultimate_loss_ratio"]
                  ].sort_values("accident_quarter").reset_index(drop=True)


def true_ultimates(query) -> pd.DataFrame | None:
    """The simulation's answer key, limited to records that passed validation, by accident quarter.
    Returns None when the answer key isn't available (e.g. inside the governed MCP copy)."""
    if not TRUTH_PATH.exists():
        return None
    truth = pd.read_csv(TRUTH_PATH, parse_dates=["loss_date"])
    valid_claims = set(query("select claim_id from marts.fct_claims").claim_id)
    valid_policies = set(query("select policy_id from marts.fct_policies").policy_id)
    keep = ((truth.status == "reported") & truth.claim_id.isin(valid_claims)) | \
           ((truth.status != "reported") & truth.policy_id.isin(valid_policies))
    truth = truth[keep]
    truth["accident_quarter"] = truth.loss_date.dt.to_period("Q").dt.start_time
    out = truth[truth.accident_quarter >= "2022-01-01"].groupby("accident_quarter").ultimate.sum()
    return out.rename("true_ultimate").reset_index()


def compare_to_truth(estimates: pd.DataFrame, truth: pd.DataFrame) -> pd.DataFrame:
    df = estimates.merge(truth, on="accident_quarter", how="left").fillna({"true_ultimate": 0.0})
    df["true_ibnr"] = df.true_ultimate - df.incurred
    df["chain_ladder_error"] = df.ultimate - df.true_ultimate
    df["bf_error"] = df.bf_ultimate - df.true_ultimate
    return df
