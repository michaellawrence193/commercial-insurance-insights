-- Grain: one row per 12-month policy term
-- The export contains exact duplicate rows; keep one per policy_id so the grain holds.
select
    policy_id,
    account_id,
    cast(effective_date as date)              as effective_date,
    cast(expiration_date as date)             as expiration_date,
    cast(written_premium as decimal(12, 2))   as written_premium,
    cast(deductible as integer)               as deductible,
    cast(property_limit as bigint)            as property_limit,
    cast(liability_limit as bigint)           as liability_limit,
    cast(is_renewal as boolean)               as is_renewal,
    cast(rate_change_pct as decimal(6, 4))    as rate_change_pct,
    cast(renewal_offer_pct as decimal(6, 4))  as renewal_offer_pct,
    cast(cancel_date as date)                 as cancel_date,
    policy_status
from {{ source('raw', 'policies') }}
qualify row_number() over (partition by policy_id order by effective_date) = 1
