-- Grain: one row per cost line item spent to win a new account
select
    cost_id,
    policy_id,
    category,
    cast(cost_date as date)                   as cost_date,
    cast(amount as decimal(10, 2))            as amount
from {{ source('raw', 'acquisition_costs') }}
