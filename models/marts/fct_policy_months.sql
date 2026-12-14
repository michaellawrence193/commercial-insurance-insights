-- Grain: one row per policy per calendar month it was in force
-- Spreads each policy's premium across the months it covered, so premium can
-- be compared with losses month by month (the basis of a loss ratio).
--
-- Known limitation: starts January 2022; policies that began in 2021 only
-- contribute the months from 2022 on.
with months as (
    select cast(m as date) as month_start,
           cast(m + interval 1 month - interval 1 day as date) as month_end
    from generate_series(date '2022-01-01', date '2026-09-01', interval 1 month) as t(m)
)

select
    p.policy_id,
    p.account_id,
    p.industry,
    p.state_code,
    p.agency_id,
    m.month_start,
    -- Days of this month the policy covered
    date_diff('day', greatest(p.effective_date, m.month_start),
                     least(p.coverage_end_date, m.month_end)) + 1     as covered_days,
    -- Not rounded: rounding each month would make the months stop adding back
    -- up to the policy total. Round only when displaying.
    p.written_premium
          * (date_diff('day', greatest(p.effective_date, m.month_start),
                              least(p.coverage_end_date, m.month_end)) + 1)
          / (date_diff('day', p.effective_date, p.expiration_date) + 1)      as earned_premium,
    -- In force on the last day of the month?
    m.month_end between p.effective_date and p.coverage_end_date      as in_force_at_month_end
from {{ ref('fct_policies') }} p
join months m
    on  p.effective_date <= m.month_end
    and p.coverage_end_date >= m.month_start
