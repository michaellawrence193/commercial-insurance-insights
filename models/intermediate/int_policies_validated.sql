-- Grain: one row per policy term
-- Business-rule checks. Failing rows are labeled with a reason, not dropped:
-- valid rows flow to marts, invalid rows go to the audit table.
select
    p.*,
    case
        when a.account_id is null                     then 'account_id not found in accounts'
        when p.expiration_date < p.effective_date     then 'expires before it takes effect'
        when p.written_premium <= 0                   then 'written_premium is zero or negative'
    end                                               as dq_issue
from {{ ref('stg_policies') }} p
left join {{ ref('stg_accounts') }} a
    on p.account_id = a.account_id
