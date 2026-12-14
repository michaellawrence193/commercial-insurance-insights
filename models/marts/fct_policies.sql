-- Grain: one row per policy term
-- Valid policies only (rejected rows: audit.rejected_records), with the
-- measures underwriters care about: premium earned so far, claims, losses.
--
-- Written premium = the full price of the 12-month term.
-- Earned premium  = the share of it "used up" so far: coverage days elapsed
--                   (through the cancel date or the as-of date) / term days.
with claim_totals as (
    select policy_id,
           count(*)                            as claim_count,
           sum(paid_amount + reserve_amount)   as incurred_losses
    from {{ ref('int_claims_validated') }}
    where dq_issue is null
    group by policy_id
)

select
    p.policy_id,
    p.account_id,
    a.industry,
    a.state_code,
    a.agency_id,
    p.effective_date,
    p.expiration_date,
    p.cancel_date,
    coalesce(p.cancel_date, p.expiration_date)              as coverage_end_date,
    p.policy_status,
    p.is_renewal,
    p.written_premium,
    p.deductible,
    p.property_limit,
    p.liability_limit,
    p.rate_change_pct,
    p.renewal_offer_pct,
    case when p.is_renewal then g.renewal_commission_pct
         else g.new_business_commission_pct end             as commission_pct,
    round(p.written_premium *
          case when p.is_renewal then g.renewal_commission_pct
               else g.new_business_commission_pct end, 2)    as commission_amount,
    round(p.written_premium * greatest(0, least(
        date_diff('day', p.effective_date,
                  least(coalesce(p.cancel_date, p.expiration_date), date '2026-09-30')) + 1,
        date_diff('day', p.effective_date, p.expiration_date) + 1
    )) / (date_diff('day', p.effective_date, p.expiration_date) + 1), 2)
                                                            as earned_premium,
    coalesce(c.claim_count, 0)                              as claim_count,
    coalesce(c.incurred_losses, 0)                          as incurred_losses
from {{ ref('int_policies_validated') }} p
join {{ ref('stg_accounts') }} a on p.account_id = a.account_id
join {{ ref('stg_agencies') }} g on a.agency_id = g.agency_id
left join claim_totals c on p.policy_id = c.policy_id
where p.dq_issue is null
