-- Grain: one row per accident quarter per development age (in months)
-- The loss development "triangle". Rows are accident quarters (when losses
-- happened); columns are ages (how long after the quarter began we looked).
-- Each cell: what we knew about that quarter's losses at that age. Reading
-- across a row shows how the estimate of a quarter's losses changed as claims
-- were reported, paid and re-estimated. Later quarters have fewer ages,
-- because time hasn't passed yet -- hence the triangle shape.
with quarters as (
    select cast(q as date) as accident_quarter
    from generate_series(date '2022-01-01', date '2026-07-01', interval 3 month) as t(q)
),

cells as (
    -- Ages 3, 6, 9... months; only evaluation dates that have already happened
    select q.accident_quarter,
           a.age_months,
           cast(q.accident_quarter + to_months(a.age_months) - interval 1 day as date) as evaluation_date
    from quarters q
    cross join (select unnest(range(3, 61, 3)) as age_months) a
    where q.accident_quarter + to_months(a.age_months) - interval 1 day <= date '2026-09-30'
),

premium as (
    select date_trunc('quarter', month_start) as accident_quarter, sum(earned_premium) as earned_premium
    from {{ ref('fct_policy_months') }} group by 1
)

select
    cl.accident_quarter,
    cl.age_months,
    cl.evaluation_date,
    count(v.claim_id)                          as reported_claims,
    coalesce(sum(v.cumulative_paid), 0)        as cumulative_paid,
    coalesce(sum(v.incurred), 0)               as incurred,
    p.earned_premium
from cells cl
left join {{ ref('fct_claim_valuations') }} v
    on  date_trunc('quarter', v.loss_date) = cl.accident_quarter
    and v.valuation_date = cl.evaluation_date
join premium p using (accident_quarter)
group by all
order by 1, 2
