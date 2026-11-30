"""
Tests for claim history, loss triangles and IBNR: the history reconciles to
the claims snapshot to the cent, the triangle reconciles to the claims, and
the reserving estimates are checked against the simulation's true answer.
"""

import pytest

import reserving


@pytest.fixture(scope="module")
def query(con):
    return lambda sql, params=None: con.execute(sql, params or []).df()


# --- Claim history ---------------------------------------------------------
def test_transactions_reconcile_to_claims_snapshot(con):
    # Summing each claim's transactions must reproduce its paid and reserve amounts exactly
    mismatches = con.execute("""
        select c.claim_id
        from marts.fct_claims c
        left join (select claim_id, sum(paid_amount) as paid, sum(reserve_change) as reserve
                   from marts.fct_claim_transactions group by 1) t using (claim_id)
        where coalesce(t.paid, 0) != c.paid_amount or coalesce(t.reserve, 0) != c.reserve_amount
    """).fetchall()
    assert mismatches == []


def test_every_claim_starts_with_a_reserve(con):
    missing = con.execute("""
        select claim_id from marts.fct_claims
        except
        select claim_id from marts.fct_claim_transactions where transaction_type = 'Reserve set'
    """).fetchall()
    assert missing == []


def test_reserves_never_go_negative(con):
    negative = con.execute("""
        select claim_id from (
            select claim_id, sum(reserve_change) over (
                partition by claim_id order by transaction_date, transaction_id) as running_reserve
            from marts.fct_claim_transactions)
        where running_reserve < -0.005
    """).fetchall()
    assert negative == []


def test_transaction_rows_reconcile_across_layers(con):
    staged, in_mart, rejected = con.execute("""
        select (select count(*) from staging.stg_claim_transactions),
               (select count(*) from marts.fct_claim_transactions),
               (select count(*) from audit.rejected_records where source_table = 'claim_transactions')
    """).fetchone()
    assert staged == in_mart + rejected


# --- Point-in-time valuations ---------------------------------------------
def test_latest_valuation_matches_snapshot(con):
    mismatches = con.execute("""
        select v.claim_id from marts.fct_claim_valuations v
        join marts.fct_claims c using (claim_id)
        where v.valuation_date = date '2026-09-30' and v.incurred != c.incurred_amount
    """).fetchall()
    assert mismatches == []


def test_valuations_one_row_per_claim_per_month(con):
    rows, distinct = con.execute("""
        select count(*), count(distinct (claim_id, valuation_date)) from marts.fct_claim_valuations
    """).fetchone()
    assert rows == distinct


# --- Triangle ---------------------------------------------------------------
def test_triangle_grain_and_no_future_cells(con):
    rows, distinct, future = con.execute("""
        select count(*), count(distinct (accident_quarter, age_months)),
               count(*) filter (where evaluation_date > date '2026-09-30')
        from marts.agg_loss_development
    """).fetchone()
    assert rows == distinct and future == 0


def test_latest_diagonal_reconciles_to_claims(con):
    # The newest cell for each accident quarter must equal today's incurred for that quarter
    gaps = con.execute("""
        with latest as (
            select accident_quarter, incurred from marts.agg_loss_development
            where evaluation_date = (select max(evaluation_date) from marts.agg_loss_development d2
                                     where d2.accident_quarter = agg_loss_development.accident_quarter)
        ),
        claims as (
            select date_trunc('quarter', loss_date) as accident_quarter, sum(incurred_amount) as incurred
            from marts.fct_claims where loss_date >= date '2022-01-01' group by 1
        )
        select l.accident_quarter from latest l join claims c using (accident_quarter)
        where abs(l.incurred - c.incurred) > 0.005
    """).fetchall()
    assert gaps == []


def test_reported_claim_counts_never_shrink(con):
    shrinking = con.execute("""
        select accident_quarter, age_months from (
            select *, lag(reported_claims) over (partition by accident_quarter order by age_months) as prev
            from marts.agg_loss_development)
        where reported_claims < prev
    """).fetchall()
    assert shrinking == []


# --- Reserving estimates ----------------------------------------------------
@pytest.fixture(scope="module")
def estimates(query):
    tri = reserving.load_triangle(query)
    return reserving.compare_to_truth(reserving.estimate_ultimates(tri), reserving.true_ultimates(query))


def test_cdf_math(query):
    factors = reserving.development_factors(reserving.load_triangle(query))
    assert factors.factor.iloc[-1] == 1.0                    # tail
    assert (factors.factor > 0).all()
    assert factors.cdf_to_ultimate.iloc[0] == pytest.approx(factors.factor.prod())


def test_ultimate_is_recorded_plus_ibnr(estimates):
    assert (estimates.ultimate - estimates.incurred - estimates.ibnr).abs().max() < 0.01
    assert (estimates.bf_ultimate - estimates.incurred - estimates.bf_ibnr).abs().max() < 0.01


def test_mature_quarters_match_the_truth(estimates):
    # Quarters a year or more old are fully developed: estimate = truth within $1
    mature = estimates[estimates.age_months >= 12]
    assert (mature.ultimate - mature.true_ultimate).abs().max() < 1


def test_bf_closer_to_truth_than_chain_ladder_on_newest_quarter(estimates):
    newest = estimates.iloc[-1]
    assert abs(newest.bf_error) <= abs(newest.chain_ladder_error)


def test_total_ultimate_within_one_percent_of_truth(estimates):
    assert estimates.bf_ultimate.sum() == pytest.approx(estimates.true_ultimate.sum(), rel=0.01)
