-- Grain: one row per policy term that reached (or is approaching) renewal
-- Model inputs ("features") plus the outcome to predict ("label"): did the
-- business renew? Terms that ended (Renewed / Lapsed) TRAIN the model; Active
-- terms are SCORED. Cancelled terms never reached a renewal decision, so
-- they're left out.
--
-- The golden rule: every feature must be known BEFORE the business decides.
-- Nothing about the next term (its premium, whether it exists) is allowed.
--
-- Simplification: claim handling is measured through the as-of date. In
-- reality the decision happens ~60 days before expiration, so a stricter
-- version would only use what was known then.
with term_claims as (
    select
        p.policy_id,
        count(c.claim_id)                                           as claim_count,
        coalesce(sum(c.incurred_amount), 0)                         as incurred_losses,
        -- A claim that took over 120 days to resolve (or is still open after 120 days)
        coalesce(bool_or(date_diff('day', c.reported_date,
                         coalesce(c.closed_date, date '2026-10-01')) > 120), false) as had_slow_claim
    from {{ ref('fct_policies') }} p
    left join {{ ref('fct_claims') }} c on c.policy_id = p.policy_id
    group by p.policy_id
),

prior_claims as (
    -- Claims on this account's EARLIER terms
    select p.policy_id, count(c.claim_id) as prior_claim_count
    from {{ ref('fct_policies') }} p
    left join {{ ref('fct_claims') }} c
        on c.account_id = p.account_id and c.loss_date < p.effective_date
    group by p.policy_id
)

select
    p.policy_id,
    p.account_id,
    p.agency_id,
    p.effective_date,
    p.expiration_date,

    -- The price lever
    p.renewal_offer_pct,
    p.written_premium,

    -- Relationship
    date_diff('day', a.customer_since, p.expiration_date) / 365.0  as tenure_years,
    not p.is_renewal                                               as is_first_term,

    -- Claims experience
    tc.claim_count,
    tc.incurred_losses,
    tc.had_slow_claim,
    pc.prior_claim_count,

    -- Coverage and business profile
    p.deductible,
    p.liability_limit,
    a.industry,
    a.state_code,
    a.revenue_band,

    -- Label: null while the policy is still active
    case p.policy_status when 'Renewed' then 1 when 'Lapsed' then 0 end as renewed
from {{ ref('fct_policies') }} p
join {{ ref('dim_accounts') }} a using (account_id)
join term_claims tc using (policy_id)
join prior_claims pc using (policy_id)
where p.policy_status in ('Renewed', 'Lapsed', 'Active')
