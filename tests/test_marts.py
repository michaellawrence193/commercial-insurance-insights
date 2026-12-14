"""
Insurance business rules and reconciliation checks on the marts. Each test
is a SQL query that should return ZERO problem rows.

The generic checks -- unique and not-null keys, foreign keys, accepted
values -- live in dbt's YAML files (models/**/_*.yml) and run inside
`dbt build`, so a failure there stops anything downstream from being built.
"""

import pytest

# ---------------------------------------------------------------------------
# Business rules (each query returns the rows that BREAK the rule)
# ---------------------------------------------------------------------------
BUSINESS_RULES = [
    ("policy expires on or after it takes effect",
     "select policy_id from marts.fct_policies where expiration_date < effective_date"),
    ("premium is positive",
     "select policy_id from marts.fct_policies where written_premium <= 0"),
    ("earned premium never exceeds written premium",
     "select policy_id from marts.fct_policies where earned_premium > written_premium + 0.01"),
    ("every loss happened while the policy was in force",
     """select c.claim_id from marts.fct_claims c join marts.fct_policies p using (policy_id)
        where c.loss_date not between p.effective_date and p.coverage_end_date"""),
    ("claims are reported on or after the loss, and closed on or after being reported",
     """select claim_id from marts.fct_claims
        where reported_date < loss_date or closed_date < reported_date"""),
    ("open claims have no closed date; closed claims have no reserve",
     """select claim_id from marts.fct_claims
        where (claim_status = 'Open' and closed_date is not null)
           or (claim_status != 'Open' and reserve_amount != 0)"""),
    ("paid and reserve amounts are never negative",
     "select claim_id from marts.fct_claims where paid_amount < 0 or reserve_amount < 0"),
    ("an account never has two overlapping policy terms",
     """select a.policy_id from marts.fct_policies a
        join marts.fct_policies b
          on a.account_id = b.account_id and a.policy_id < b.policy_id
         and a.effective_date <= b.coverage_end_date
         and b.effective_date <= a.coverage_end_date"""),
]


@pytest.mark.parametrize("rule, sql", BUSINESS_RULES, ids=[r[0] for r in BUSINESS_RULES])
def test_business_rule(con, rule, sql):
    violations = con.execute(sql).fetchall()
    assert violations == [], f"Rule broken ({rule}): {violations[:5]}"


# ---------------------------------------------------------------------------
# Reconciliation: nothing lost or invented between layers
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("staging, mart, source", [
    ("staging.stg_policies", "marts.fct_policies", "policies"),
    ("staging.stg_claims", "marts.fct_claims", "claims"),
    ("staging.stg_acquisition_costs", "marts.fct_acquisition_costs", "acquisition_costs"),
])
def test_rows_reconcile_across_layers(con, staging, mart, source):
    staged, in_mart, rejected = con.execute(f"""
        select (select count(*) from {staging}),
               (select count(*) from {mart}),
               (select count(*) from audit.rejected_records where source_table = '{source}')
    """).fetchone()
    assert staged == in_mart + rejected


def test_incurred_losses_reconcile_policies_to_claims(con):
    on_policies, on_claims = con.execute("""
        select (select sum(incurred_losses) from marts.fct_policies),
               (select sum(incurred_amount) from marts.fct_claims)
    """).fetchone()
    assert on_policies == on_claims


def test_monthly_earned_premium_reconciles_to_policies(con):
    # For policies that started inside the monthly window, spreading premium
    # across months must add back up to the policy's earned premium.
    gaps = con.execute("""
        select p.policy_id
        from marts.fct_policies p
        join (select policy_id, sum(earned_premium) as monthly_total
              from marts.fct_policy_months group by 1) m using (policy_id)
        where p.effective_date >= date '2022-01-01'
          and abs(p.earned_premium - m.monthly_total) > 0.01
    """).fetchall()
    assert gaps == [], f"Earned premium doesn't reconcile for {len(gaps)} policies, e.g. {gaps[:3]}"
