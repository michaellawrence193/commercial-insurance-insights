-- Grain: one row per claim
-- Incurred loss = paid so far + reserve (estimate of what's still to be paid).
select
    c.claim_id,
    c.policy_id,
    c.account_id,
    p.industry,
    p.state_code,
    p.agency_id,
    c.cause_of_loss,
    c.loss_date,
    c.reported_date,
    c.closed_date,
    c.claim_status,
    c.paid_amount,
    c.reserve_amount,
    c.paid_amount + c.reserve_amount                  as incurred_amount,
    date_diff('day', c.loss_date, c.reported_date)    as days_to_report,
    date_diff('day', c.reported_date, c.closed_date)  as days_to_close
from {{ ref('int_claims_validated') }} c
join {{ ref('fct_policies') }} p on c.policy_id = p.policy_id
where c.dq_issue is null
