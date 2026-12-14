-- Grain: one row per claim per month-end, from the month it was reported
-- What every claim looked like at each month-end: paid so far, case reserve,
-- incurred. This "point-in-time" view answers questions like "what did we
-- think Q1's losses were back in June?" -- the raw material of loss development.
with month_ends as (
    select cast(m + interval 1 month - interval 1 day as date) as valuation_date
    from generate_series(date '2021-01-01', date '2026-09-01', interval 1 month) as t(m)
)

select
    c.claim_id,
    c.policy_id,
    c.industry,
    c.cause_of_loss,
    c.loss_date,
    m.valuation_date,
    coalesce(sum(t.paid_amount), 0)                        as cumulative_paid,
    coalesce(sum(t.reserve_change), 0)                     as case_reserve,
    coalesce(sum(t.paid_amount + t.reserve_change), 0)     as incurred
from {{ ref('fct_claims') }} c
join month_ends m
    on m.valuation_date >= c.reported_date
left join {{ ref('fct_claim_transactions') }} t
    on  t.claim_id = c.claim_id
    and t.transaction_date <= m.valuation_date
group by all
