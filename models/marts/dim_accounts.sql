-- Grain: one row per insured business
-- Governance: no owner name, email, phone or tax ID. Analysts and AI tools
-- get the business attributes they need without the sensitive details.
select
    account_id,
    business_name,
    industry,
    city,
    state_code,
    agency_id,
    annual_revenue,
    case
        when annual_revenue < 500000  then 'Under $500K'
        when annual_revenue < 1000000 then '$500K-$1M'
        when annual_revenue < 3000000 then '$1M-$3M'
        else '$3M+'
    end                                       as revenue_band,
    employees,
    years_in_business,
    owner_email is not null                   as has_email_on_file,
    first_policy_date,
    customer_since
from {{ ref('stg_accounts') }}
