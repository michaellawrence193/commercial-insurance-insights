-- Grain: one row per insured business
-- Note: this table holds sensitive data (owner name, email, phone, tax ID).
-- It stays in staging; the marts expose only non-identifying attributes.
select
    account_id,
    trim(business_name)                       as business_name,
    industry,
    trim(city)                                as city,
    -- Source allowed free-text states ('fl', 'Texas'); standardize to 2-letter codes
    case upper(trim(state))
        when 'TEXAS'          then 'TX'
        when 'FLORIDA'        then 'FL'
        when 'GEORGIA'        then 'GA'
        when 'SOUTH CAROLINA' then 'SC'
        when 'NORTH CAROLINA' then 'NC'
        else upper(trim(state))
    end                                       as state_code,
    agency_id,
    cast(annual_revenue as bigint)            as annual_revenue,
    cast(employees as integer)                as employees,
    cast(years_in_business as integer)        as years_in_business,
    owner_name,
    lower(trim(owner_email))                  as owner_email,
    owner_phone,
    tax_id,
    cast(first_policy_date as date)           as first_policy_date,
    cast(customer_since as date)              as customer_since
from {{ source('raw', 'accounts') }}
