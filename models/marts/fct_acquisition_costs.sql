-- Grain: one row per cost line item spent to win a new account
-- Valid lines only, with the policy's industry and agency for analysis.
select
    c.cost_id,
    c.policy_id,
    p.account_id,
    p.industry,
    p.agency_id,
    c.category,
    c.cost_date,
    c.amount
from {{ ref('int_acquisition_costs_validated') }} c
join {{ ref('fct_policies') }} p on c.policy_id = p.policy_id
where c.dq_issue is null
