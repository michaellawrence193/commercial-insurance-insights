"""
Tests for the shared headline metrics: the ratios are internally consistent
and every piece reconciles to the warehouse.
"""

import pytest

import metrics


@pytest.fixture(scope="module")
def query(con):
    return lambda sql, params=None: con.execute(sql, params or []).df()


@pytest.fixture(scope="module")
def last_12(query):
    return metrics.book_kpis(query)["last_12_months"]


def test_combined_ratio_is_loss_plus_expense(last_12):
    assert last_12["combined_ratio"] == pytest.approx(last_12["loss_ratio"] + last_12["expense_ratio"])


def test_expense_ratio_adds_up(last_12):
    expenses = last_12["commission"] + last_12["acquisition_costs"] + last_12["other_expenses"]
    assert last_12["expense_ratio"] == pytest.approx(expenses / last_12["earned_premium"])


def test_underwriting_profit_matches_combined_ratio(last_12):
    assert last_12["underwriting_profit"] == pytest.approx(
        last_12["earned_premium"] * (1 - last_12["combined_ratio"]), rel=1e-9)


def test_earned_commission_reconciles_to_policies(con, query):
    # For terms that are fully earned and wholly inside the monthly window, earned
    # commission across all months must equal the commission on the policy
    gaps = con.execute("""
        select p.policy_id
        from marts.fct_policies p
        join (select policy_id, sum(earned_premium) as earned from marts.fct_policy_months group by 1) m
          using (policy_id)
        where p.effective_date >= date '2022-01-01' and p.policy_status = 'Renewed'
          and abs(m.earned * p.commission_pct - p.commission_amount) > 0.01
    """).fetchall()
    assert gaps == []


def test_industries_add_up_to_the_book(query, last_12):
    by_industry = metrics.by_industry(query)
    assert by_industry.earned_premium.sum() == pytest.approx(last_12["earned_premium"])
    assert by_industry.incurred_losses.sum() == pytest.approx(last_12["incurred_losses"])
    assert by_industry.policies_in_force.sum() == last_12["policies_in_force"]


def test_unknown_industry_rejected(query):
    with pytest.raises(ValueError):
        metrics.book_kpis(query, ["Bakery"])
