"""
Tests for the pricing economics: every active policy has the inputs it
needs, the profit math adds up, and the break-even logic is sound.
"""

import joblib
import numpy as np
import pytest

import economics
import train_model

MODEL_INPUTS = train_model.NUMERIC_FEATURES + train_model.CATEGORICAL_FEATURES


@pytest.fixture(scope="module")
def policies(con):
    return economics.load_active_policies(lambda sql, params=None: con.execute(sql, params or []).df())


@pytest.fixture(scope="module")
def model():
    if not train_model.MODEL_PATH.exists():
        pytest.skip("Run src/train_model.py first")
    return joblib.load(train_model.MODEL_PATH)


def test_one_row_per_active_policy(con, policies):
    active = con.execute("select count(*) from marts.fct_policies where policy_status = 'Active'").fetchone()[0]
    assert len(policies) == active
    assert policies.policy_id.is_unique


def test_every_policy_has_pricing_inputs(policies):
    needed = ["expected_loss_ratio", "credibility", "renewal_commission_pct",
              "new_business_commission_pct", "industry_loss_ratio", "avg_acquisition_cost"]
    assert policies[needed].notna().all().all()


def test_credibility_is_a_weight(policies):
    assert policies.credibility.between(0, 1).all()


def test_expected_loss_ratio_is_between_own_and_industry(policies):
    # A credibility-weighted blend must land between its two ingredients
    own = (policies.incurred_to_date / policies.earned_to_date).fillna(policies.industry_loss_ratio)
    low = np.minimum(own, policies.industry_loss_ratio) - 1e-9
    high = np.maximum(own, policies.industry_loss_ratio) + 1e-9
    assert policies.expected_loss_ratio.between(low, high).all()


def test_every_policy_in_exactly_one_risk_tier(policies):
    assert set(policies.risk_tier) <= {t[0] for t in economics.RISK_TIERS}


def test_profit_is_the_sum_of_its_parts(policies, model):
    r = economics.offer_economics(policies, model, MODEL_INPUTS, 0.05)
    assert r["expected_profit"] == pytest.approx(r["profit_from_renewals"] + r["profit_from_replacements"])
    assert r["expected_renewals"] + r["expected_lapses"] == pytest.approx(len(policies))


def test_higher_increases_mean_fewer_renewals(policies, model):
    curve = economics.offer_curve(policies, model, MODEL_INPUTS)
    assert curve.expected_renewals.is_monotonic_decreasing


def test_break_even_is_the_peak(policies, model):
    curve = economics.offer_curve(policies, model, MODEL_INPUTS)
    best = economics.break_even_offer(curve)
    assert curve.loc[curve.offer == best, "expected_profit"].iloc[0] == curve.expected_profit.max()


def test_riskier_tiers_justify_higher_increases(policies, model):
    tiers = economics.tiered_pricing(policies, model, MODEL_INPUTS).set_index("risk_tier").break_even_offer
    names = [t[0] for t in economics.RISK_TIERS if t[0] in tiers.index]
    assert list(tiers[names]) == sorted(tiers[names])
