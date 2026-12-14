-- Grain: one row per claim transaction
-- Incurred change = paid + change in case reserve. Summing a claim's
-- transactions reproduces its paid and reserve amounts exactly.
select
    t.transaction_id,
    t.claim_id,
    c.policy_id,
    c.industry,
    c.cause_of_loss,
    c.loss_date,
    t.transaction_date,
    t.transaction_type,
    t.paid_amount,
    t.reserve_change,
    t.paid_amount + t.reserve_change               as incurred_change
from {{ ref('int_claim_transactions_validated') }} t
join {{ ref('fct_claims') }} c on t.claim_id = c.claim_id
where t.dq_issue is null
