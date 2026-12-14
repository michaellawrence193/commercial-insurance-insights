-- Grain: one row per claim
-- A claim only counts against a policy if the loss happened while the policy
-- was in force. Claims on quarantined policies are quarantined with them
-- ("cascading"), so loss ratios never mix trusted and untrusted records.
select
    c.*,
    case
        when p.policy_id is null                      then 'policy_id not found in policies'
        when p.dq_issue is not null                   then 'parent policy quarantined'
        when c.loss_date < p.effective_date
          or c.loss_date > coalesce(p.cancel_date, p.expiration_date)
                                                      then 'loss date outside policy period'
        when c.closed_date < c.reported_date          then 'closed before reported'
    end                                               as dq_issue
from {{ ref('stg_claims') }} c
left join {{ ref('int_policies_validated') }} p
    on c.policy_id = p.policy_id
