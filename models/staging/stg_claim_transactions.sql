-- Grain: one row per claim transaction (reserve set, payment, reserve change, close)
select
    transaction_id,
    claim_id,
    cast(transaction_date as date)            as transaction_date,
    transaction_type,
    cast(paid_amount as decimal(12, 2))       as paid_amount,
    cast(reserve_change as decimal(12, 2))    as reserve_change
from {{ source('raw', 'claim_transactions') }}
