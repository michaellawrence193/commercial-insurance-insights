-- Grain: one row per independent agency
select
    agency_id,
    trim(agency_name)                                   as agency_name,
    upper(trim(state))                                  as state_code,
    cast(new_business_commission_pct as decimal(5, 3))  as new_business_commission_pct,
    cast(renewal_commission_pct as decimal(5, 3))       as renewal_commission_pct
from {{ source('raw', 'agencies') }}
