-- Grain: one row per acquisition cost line item
select
    c.*,
    case
        when p.policy_id is null                      then 'policy_id not found in policies'
        when p.dq_issue is not null                   then 'parent policy quarantined'
        when p.is_renewal                             then 'policy is a renewal, not new business'
        when c.amount <= 0                            then 'amount is zero or negative'
    end                                               as dq_issue
from {{ ref('stg_acquisition_costs') }} c
left join {{ ref('int_policies_validated') }} p
    on c.policy_id = p.policy_id
