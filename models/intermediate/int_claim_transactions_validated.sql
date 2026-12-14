-- Grain: one row per claim transaction
-- A transaction is only trustworthy if its claim is; transactions on a
-- quarantined claim are quarantined with it.
select
    t.*,
    case
        when c.claim_id is null                       then 'claim_id not found in claims'
        when c.dq_issue is not null                   then 'parent claim quarantined'
        when t.transaction_date < c.reported_date     then 'transaction before claim was reported'
    end                                               as dq_issue
from {{ ref('stg_claim_transactions') }} t
left join {{ ref('int_claims_validated') }} c
    on t.claim_id = c.claim_id
