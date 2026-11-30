# Commercial Insurance Insights

An end-to-end analytics engineering project for **Keystone Mutual**, a fictional
insurer that sells Business Owner's Policies (property + general liability) to
small businesses through independent agencies: from messy policy-system data to
tested data models, retention prediction, pricing economics and a dashboard.

> **Status:** Part 1 of 3 complete — source data, SQL models and data quality tests.

## Why this project

An insurer's decisions — how to price a renewal, which industries to grow, which
accounts are at risk of leaving — rest on policy and claims data that arrives
messy. This project walks through the lifecycle an analytics engineer owns:
**source data → modeling → data quality → prediction → a product people use to decide.**

## Roadmap

| Part | What | Tools | Status |
|---|---|---|---|
| 1 | Source data with planted issues; layered SQL models; data quality tests | Python, DuckDB, pytest | ✅ |
| 2 | Retention model and break-even premium increase (losses + cost to replace an account) | scikit-learn | ⬜ |
| 3 | Dashboard and AI access via an MCP server | Streamlit, MCP | ⬜ |

## The source data

`src/generate_data.py` simulates the book from 2021 to October 2026 (~1,130 policies
in force at any time). Each account buys a 12-month policy, may file claims, then
is offered a renewal premium and **renews, lapses** (takes its business elsewhere),
or is **cancelled** mid-term. Lapsed accounts are replaced by new business won by
the agencies. Renewal decisions follow realistic drivers — the size of the premium
increase, tenure, a slow claim experience — which Part 2 will try to rediscover.

| Table | Grain (one row = …) | Primary key | Foreign keys |
|---|---|---|---|
| `agencies` | an independent agency | `agency_id` | — |
| `accounts` | an insured business | `account_id` | `agency_id` |
| `policies` | a 12-month policy term | `policy_id` | `account_id` |
| `claims` | a reported loss | `claim_id` | `policy_id`, `account_id` |
| `acquisition_costs` | a cost line item to win a new account | `cost_id` | `policy_id` |

The generator plants eight kinds of problems — duplicate policies, orphan claims,
**losses outside the policy period**, backwards dates, invalid premiums, missing
emails, inconsistent state codes, claims closed before they were reported — and
writes an answer key to `data/raw/_planted_issues.json`.

## The data model

`src/build_models.py` loads the CSVs into DuckDB and builds SQL models in layers,
the same pattern dbt uses. Each `.sql` file in `models/` documents its grain.

```
raw  ──►  staging  ──►  intermediate  ──►  marts
                              │
                              └──►  audit
```

| Mart | Grain (one row = …) | Notes |
|---|---|---|
| `dim_agencies` | an agency | New-business and renewal commission rates |
| `dim_accounts` | an insured business | **No owner name, email, phone or tax ID** |
| `fct_policies` | a policy term | Written vs. **earned** premium, commission, claims, incurred losses |
| `fct_claims` | a claim | Incurred = paid + reserve; days to report and to close |
| `fct_policy_months` | a policy in a month | Earned premium by month — the basis of loss ratios |

**Insurance-specific rules:**
- A claim only counts against a policy if the **loss happened while the policy was
  in force**. Losses outside the period are quarantined.
- Claims on a quarantined policy are **quarantined with it** (cascading), so loss
  ratios never mix trusted and untrusted records.
- Monthly earned premium isn't rounded in the model, so it adds back up to each
  policy's total exactly; rounding happens only when displaying.

## Data quality tests

`pytest` runs 43 tests in under a second:

| Test file | What it checks |
|---|---|
| `test_marts.py` | Grain, referential integrity, accepted values, business rules (coverage period, no overlapping terms, earned ≤ written), and reconciliation (rows, incurred losses, and monthly earned premium) |
| `test_planted_issues.py` | The pipeline caught **exactly** the planted records, by ID |
| `test_governance.py` | No sensitive owner data in any mart |

## Getting started

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python src/generate_data.py      # 1. create the raw source data
python src/build_models.py       # 2. build the warehouse
pytest                           # 3. run the data quality tests

# Explore with any SQL query:
python src/query.py "select industry, round(sum(incurred_losses) / sum(earned_premium), 3) as loss_ratio from marts.fct_policies group by 1 order by 2 desc"
```

## How I built this

Built AI-first with Claude as a pair programmer: it drafted code, and I ran,
reviewed, modified and tested every piece until I could explain and defend each
design decision. It reuses the architecture of my
[multifamily-insights](https://github.com/michaellawrence193/multifamily-insights)
project, applied to a different industry.
