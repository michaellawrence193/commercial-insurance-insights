-- Grain: one row per claim (a reported loss)
select
    claim_id,
    policy_id,
    account_id,
    cause_of_loss,
    cast(loss_date as date)                   as loss_date,
    cast(reported_date as date)               as reported_date,
    cast(closed_date as date)                 as closed_date,
    claim_status,
    cast(paid_amount as decimal(12, 2))       as paid_amount,
    cast(reserve_amount as decimal(12, 2))    as reserve_amount
from {{ source('raw', 'claims') }}
