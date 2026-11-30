"""
Tests for the retention model's inputs and outputs: features keep the policy
grain, never contain the outcome, and every active policy gets one valid score.
"""

import pytest


def test_features_one_row_per_policy(con):
    rows, distinct = con.execute(
        "select count(*), count(distinct policy_id) from ml.policy_renewal_features").fetchone()
    assert rows == distinct


def test_features_cover_every_renewal_decision(con):
    expected = con.execute("""
        select count(*) from marts.fct_policies where policy_status in ('Renewed', 'Lapsed', 'Active')
    """).fetchone()[0]
    actual = con.execute("select count(*) from ml.policy_renewal_features").fetchone()[0]
    assert actual == expected, "A join dropped or duplicated policies"


def test_label_matches_status(con):
    mismatches = con.execute("""
        select f.policy_id from ml.policy_renewal_features f
        join marts.fct_policies p using (policy_id)
        where (f.renewed is null) != (p.policy_status = 'Active')
           or (f.renewed = 1) != (p.policy_status = 'Renewed')
    """).fetchall()
    assert mismatches == []


def test_no_outcome_columns_in_features(con):
    # Anything describing what happened AFTER the renewal decision is leakage
    leaky = con.execute("""
        select column_name from information_schema.columns
        where table_schema = 'ml' and table_name = 'policy_renewal_features'
          and (column_name in ('policy_status', 'cancel_date', 'rate_change_pct')
               or column_name like 'next_%')
    """).fetchall()
    assert leaky == [], f"Possible leakage columns: {leaky}"


def test_no_sensitive_columns_in_features(con):
    leaks = con.execute("""
        select column_name from information_schema.columns
        where table_schema = 'ml' and column_name in ('owner_name', 'owner_email', 'owner_phone', 'tax_id')
    """).fetchall()
    assert leaks == []


def scores_exist(con) -> bool:
    return con.execute("""
        select count(*) from information_schema.tables
        where table_schema = 'ml' and table_name = 'retention_scores'
    """).fetchone()[0] == 1


def test_every_active_policy_scored_once(con):
    if not scores_exist(con):
        pytest.skip("Run src/train_model.py to create scores")
    active, scored, distinct = con.execute("""
        select (select count(*) from marts.fct_policies where policy_status = 'Active'),
               (select count(*) from ml.retention_scores),
               (select count(distinct policy_id) from ml.retention_scores)
    """).fetchone()
    assert active == scored == distinct


def test_scores_are_valid_probabilities(con):
    if not scores_exist(con):
        pytest.skip("Run src/train_model.py to create scores")
    bad = con.execute("""
        select count(*) from ml.retention_scores
        where p_renew not between 0 and 1 or risk_tier not in ('High', 'Medium', 'Low')
    """).fetchone()[0]
    assert bad == 0
