"""
Known-answer tests: the generator recorded exactly which records it corrupted
(data/raw/_planted_issues.json). Each test checks the pipeline caught exactly
those records -- compared by ID, so a check can't pass by catching the wrong ones.
"""

from conftest import ids


def rejected_for(con, issue: str) -> set:
    return ids(con, f"select record_id from audit.rejected_records where dq_issue = '{issue}'")


def test_duplicates_exist_in_raw_but_not_in_staging(con, answer_key):
    raw = ids(con, "select policy_id from raw.policies group by 1 having count(*) > 1")
    staged = ids(con, "select policy_id from staging.stg_policies group by 1 having count(*) > 1")
    assert raw == set(answer_key["duplicate_policies"])
    assert staged == set()


def test_orphan_claims_rejected(con, answer_key):
    assert rejected_for(con, "policy_id not found in policies") == set(answer_key["orphan_policy_claims"])


def test_losses_outside_coverage_rejected(con, answer_key):
    assert rejected_for(con, "loss date outside policy period") == set(answer_key["loss_outside_policy_period_claims"])


def test_backwards_policies_rejected(con, answer_key):
    assert rejected_for(con, "expires before it takes effect") == set(answer_key["expiration_before_effective_policies"])


def test_invalid_premium_rejected(con, answer_key):
    assert rejected_for(con, "written_premium is zero or negative") == set(answer_key["invalid_premium_policies"])


def test_claims_closed_before_reported_rejected(con, answer_key):
    assert rejected_for(con, "closed before reported") == set(answer_key["closed_before_reported_claims"])


def test_nothing_rejected_that_was_not_planted(con, answer_key):
    planted = set().union(*(answer_key[k] for k in [
        "orphan_policy_claims", "loss_outside_policy_period_claims",
        "expiration_before_effective_policies", "invalid_premium_policies",
        "closed_before_reported_claims",
    ]))
    # Records quarantined only because their parent policy was are checked below
    rejected = ids(con, """
        select record_id from audit.rejected_records
        where dq_issue not in ('parent policy quarantined', 'parent claim quarantined')
    """)
    assert rejected == planted, f"Unexpected rejections: {rejected - planted}"


def test_cascaded_rejections_belong_to_planted_policies(con, answer_key):
    bad_policies = set(answer_key["expiration_before_effective_policies"]) | set(answer_key["invalid_premium_policies"])
    parents = ids(con, """
        select c.policy_id from audit.rejected_records r
        join staging.stg_claims c on r.record_id = c.claim_id
        where r.dq_issue = 'parent policy quarantined'
        union
        select a.policy_id from audit.rejected_records r
        join staging.stg_acquisition_costs a on r.record_id = a.cost_id
        where r.dq_issue = 'parent policy quarantined'
    """)
    assert parents <= bad_policies


def test_state_codes_standardized(con, answer_key):
    fixed = ids(con, f"""
        select state_code from marts.dim_accounts
        where account_id in {tuple(answer_key["nonstandard_state_accounts"])}
    """)
    assert fixed <= {"FL", "TX"}


def test_missing_emails_kept_and_surfaced(con, answer_key):
    flagged = ids(con, "select account_id from marts.dim_accounts where not has_email_on_file")
    assert flagged == set(answer_key["missing_email_accounts"])


def test_cascaded_transactions_belong_to_planted_claims(con, answer_key):
    bad_claims = set().union(*(answer_key[k] for k in [
        "orphan_policy_claims", "loss_outside_policy_period_claims", "closed_before_reported_claims"]))
    parents = ids(con, """
        select t.claim_id from audit.rejected_records r
        join staging.stg_claim_transactions t on r.record_id = t.transaction_id
        where r.dq_issue = 'parent claim quarantined'
    """)
    assert parents == bad_claims
