# Commercial Insurance Insights

[![Tests](https://github.com/michaellawrence193/commercial-insurance-insights/actions/workflows/tests.yml/badge.svg)](https://github.com/michaellawrence193/commercial-insurance-insights/actions/workflows/tests.yml)

An end-to-end analytics engineering project for **Keystone Mutual**, a fictional
insurer that sells Business Owner's Policies (property + general liability) to
small businesses through independent agencies: from messy policy-system data to
tested data models, retention prediction, pricing economics and a dashboard.

> **Status:** All 3 parts complete — from raw policy data to a live dashboard and an AI-queryable data product.
>
> **Live dashboard:** [Keystone Insurance Insights](https://commercial-insurance-insights-mxdjbwqysxdruaroqqgurs.streamlit.app/)

## Why this project

An insurer's decisions — how to price a renewal, which industries to grow, which
accounts are at risk of leaving — rest on policy and claims data that arrives
messy. This project walks through the lifecycle an analytics engineer owns:
**source data → modeling → data quality → prediction → a product people use to decide.**

## Roadmap

| Part | What | Tools | Status |
|---|---|---|---|
| 1 | Source data with planted issues; layered SQL models; data quality tests | Python, DuckDB, pytest | ✅ |
| 2 | Retention model and break-even premium increase (losses + cost to replace an account) | scikit-learn | ✅ |
| 3 | Dashboard and AI access via an MCP server | Streamlit, MCP | ✅ |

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
| `claim_transactions` | a change to a claim: reserve set, payment, revision, close | `transaction_id` | `claim_id` |

The generator plants eight kinds of problems — duplicate policies, orphan claims,
**losses outside the policy period**, backwards dates, invalid premiums, missing
emails, inconsistent state codes, claims closed before they were reported — and
writes an answer key to `data/raw/_planted_issues.json`.

## The data model

The warehouse is built with **dbt**, in the standard ELT pattern:

1. **Extract + load (Python):** `src/build_models.py` copies the raw CSVs into DuckDB's
   `raw` schema, every column as text, exactly as received.
2. **Transform (dbt):** `dbt build` runs every model in `models/` in the order their
   `ref()` dependencies require, and **tests each model right after building it**. If a
   test fails, everything downstream is skipped, so bad data never reaches the dashboard.

Every model and key column is documented in YAML next to the SQL, and dbt generates a
browsable docs site with a **lineage graph** tracing any table back to its raw sources:

```powershell
dbt docs generate --profiles-dir .
dbt docs serve --profiles-dir .
```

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
| `fct_acquisition_costs` | a cost line to win a new account | Underwriting, inspection, marketing, agency incentives |
| `fct_claim_transactions` | a claim transaction | Sums to each claim's paid and reserve, to the cent |
| `fct_claim_valuations` | a claim at a month-end | **Point-in-time** paid, reserve and incurred |
| `agg_loss_development` | an accident quarter at an age | The loss development triangle |

**Insurance-specific rules:**
- A claim only counts against a policy if the **loss happened while the policy was
  in force**. Losses outside the period are quarantined.
- Claims on a quarantined policy are **quarantined with it** (cascading), so loss
  ratios never mix trusted and untrusted records.
- Monthly earned premium isn't rounded in the model, so it adds back up to each
  policy's total exactly; rounding happens only when displaying.

## Data quality tests

Tests run in two places, each doing what it's best at:

- **dbt (43 tests, inside `dbt build`):** unique and not-null keys, foreign keys and
  accepted values, declared in YAML next to each model. A failure stops the build.
- **pytest (82 tests):** insurance business rules, reconciliation, known-answer checks
  against the planted issues and true losses, model and pricing logic, governance.

**GitHub Actions** runs the full pipeline and both test suites on every push (badge at top).

| Test file | What it checks |
|---|---|
| `test_marts.py` | Business rules (coverage period, no overlapping terms, earned ≤ written) and reconciliation (rows, incurred losses, monthly earned premium) |
| `test_metrics.py` | Loss, expense and combined ratios are consistent; commission and industries reconcile to the book |
| `test_planted_issues.py` | The pipeline caught **exactly** the planted records, by ID |
| `test_governance.py` | No sensitive owner data in any mart |
| `test_ml.py` | Features keep the policy grain, contain no outcome columns, and every active policy gets one valid score |
| `test_loss_development.py` | Claim history reconciles to the snapshot, the triangle reconciles to claims, and IBNR estimates are checked against the **true** answer |
| `test_mcp_server.py` | The AI can't reach raw/staging data, owner details, files, or write anything; curated tools match the warehouse |
| `test_economics.py` | Pricing inputs are complete, credibility weights are valid, profit adds up, and riskier tiers justify higher increases |

## Retention model

**Business question:** which accounts are likely to leave at renewal, and why?

`src/train_model.py` trains on policy terms that already reached renewal and scores
every active policy. Inputs are limited to what's known before the business decides:
the premium increase offered, tenure, first-term status, claims and claim handling,
coverage and business profile.

| Model | Test AUC |
|---|---|
| Always guess "renews" | 0.500 |
| **Logistic regression** | **0.621** |
| **Best possible** — the simulation's own formula | **0.632** |
| With a leaky "next term" feature (invalid) | 0.999 |

- **Ceiling check.** Because the data is simulated, the true renewal probability of
  every business is known. The model reaches 98% of the best AUC achievable, so
  improving it would take new data, not a more complex algorithm.
- **Accuracy is the wrong yardstick here:** 78% of accounts renew, so "everyone
  renews" is right 77.6% of the time, slightly *more* often than the model at a 50%
  cutoff. AUC measures what matters: ranking who's at risk.
- **Time-based split** and a **leakage demo**, as in the multifamily project.

## Break-even premium increases

`src/economics.py` prices any renewal increase over the next 12 months:

```
If the account renews:  premium × (1 + increase) − commission − expenses − expected claims
If it leaves:           a replacement account after ~3 months, at a higher commission and
                        loss ratio, minus the cost of winning it
Expected profit       = P(renew) × renew + (1 − P(renew)) × leave
```

**Expected claims use credibility weighting**, a standard actuarial method: each
account's own loss history is blended with its industry's average, and trusted more
the more years of history it has.

**Findings:**

- **Every lost account costs money.** A replacement pays a higher new-business
  commission, runs a higher loss ratio (61.5% vs. 49.3% for renewals — accounts with
  bad losses get surcharged and leave, so the renewing book keeps the better risks),
  and costs ~$570 to win.
- **The break-even depends on the account's risk:**

  | Risk tier | Accounts | Expected loss ratio | Break-even increase |
  |---|---|---|---|
  | Profitable | 763 | 28% | 0% |
  | Average | 249 | 56% | 0.5% |
  | Unprofitable | 126 | 122% | 20% (top of range) |

- **Unprofitable accounts lose money at any increase up to 20%**, so the real
  options are re-underwriting (a higher deductible, loss-control requirements) or
  non-renewal, not just a bigger price.
- **Pricing by tier earns ~$82K more a year (+12%)** than the best single flat increase.

**Assumptions and limits:** 10% expense ratio, 5% loss trend, 3 months to replace an
account, a 12-month horizon (repeated 0% increases while claim costs rise would erode
margins over several years), and a retention model that shows association rather
than proof of cause. Renewal pricing is also regulated: rates follow filed rating
plans, and several states restrict using a customer's likelihood to renew in pricing,
so tiers based on **loss experience** (experience rating) are the defensible version.

## Loss development and IBNR

The claims table is a snapshot; `claim_transactions` is the history behind it — the first
reserve estimate, payments, revisions and closure. From it, `fct_claim_valuations` shows what
every claim looked like at each month-end, and `agg_loss_development` builds the **loss
triangle**: what each accident quarter's losses looked like 3, 6, 9… months in.

`src/reserving.py` estimates each quarter's **ultimate** losses and the **IBNR** (losses that
happened but aren't fully recorded yet) two ways:

- **Chain ladder:** learn from older quarters how much losses grow at each age, and apply it.
- **Bornhuetter-Ferguson:** for young quarters, lean on an expected loss ratio instead of a thin
  early record.

**Because the data is simulated, the true answer is known** (the generator records every claim's
true final cost, including claims not yet reported), so the estimates can be checked — something
real insurers can only do years later:

| Last 4 quarters | Loss ratio |
|---|---|
| Recorded today | 40.2% |
| Chain ladder | 40.7% |
| Bornhuetter-Ferguson | 41.0% |
| **True final** | **41.8%** |

**Findings:**

- **The drop from a 69% to a ~41% loss ratio is real**, not an artifact of immature data:
  unreported and developing claims account for under 2 points.
- **Injury claims start under-reserved** and end ~34% above their first estimate; property claims
  end ~4% below. That's why liability lines need longer development.
- **The newest quarter is the hard part.** Both methods underestimated its IBNR ($15K and $24K vs.
  $49K true) because of a few unusually large late claims. Bornhuetter-Ferguson came closer, which
  is why actuaries use it for young periods. IBNR for the newest quarter is a range, not a number.
- This book is mostly property and develops within ~9 months; general liability takes years.

## Profitability: combined ratio

The **combined ratio** is the insurer's headline profitability number: losses plus
underwriting expenses, as a share of earned premium. Under 100% means the insurance itself
made money, before any investment income. Defined once in `src/metrics.py`:

- **Expenses** = agency commission (earned along with the premium), the actual cost of winning
  new accounts, and other operating costs (an assumed 10% of premium; the data has no expense
  ledger). Claims-handling costs (LAE) aren't modeled.

**Last 12 months: 67.6% combined** (40.2% losses + 27.4% expenses), down from 96.5% the year
before. Of each premium dollar: 40¢ claims, 12¢ commission, 5¢ winning new accounts, 10¢ other
costs, leaving 32¢ of underwriting profit. **Office accounts have the lowest losses but the
highest expense ratio (33%)**: winning one costs about the same as winning a restaurant, for far
less premium.

## Dashboard

`src/dashboard.py` is a Streamlit app, filterable by industry:

- **Book overview:** policies in force, earned premium, loss ratio, **combined ratio** and
  retention (last 12 months vs. the 12 before), where each premium dollar went, monthly
  premium, a rolling 12-month loss ratio, and a by-industry table.
- **Renewal pricing:** a slider for the renewal increase, the **break-even curve** of
  expected 12-month profit, break-even by **risk tier**, and renewals in the next 90 days
  ranked by risk of lapsing.
- **Claims:** frequency, severity and time to close by cause of loss.
- **Loss development:** the loss triangle, how quickly losses develop, IBNR by two methods, and how
  the estimates compare with the true answer.
- **Data quality:** records received, deduplicated, quarantined and used, and known limitations.

Metric definitions live in one module, `src/metrics.py`, used by both the dashboard and
the MCP server, so "loss ratio" means exactly the same thing everywhere. On a fresh
deploy the app builds the warehouse and trains the model itself.

## AI access (MCP server)

`src/mcp_server.py` lets an AI assistant like Claude answer questions in plain English,
such as *"What's the loss ratio for contractors, and is it improving?"* or *"What renewal
increase earns the most for unprofitable accounts?"*

| Tool | What it does |
|---|---|
| `book_summary` | Policies in force, premium, loss ratio, retention and open claims, with definitions |
| `pricing_what_if` | Renewals and expected profit at any increase, plus break-even overall and by risk tier |
| `at_risk_renewals` | Upcoming renewals most likely to lapse, with expected loss ratio |
| `claims_summary` | Claims by cause: count, incurred, average size, days to close |
| `loss_development` | IBNR and ultimate loss ratios by accident quarter, and development factors |
| `list_tables` / `run_sql` | Documented tables and read-only SQL for anything else |

**Governance by construction:** `run_sql` queries an in-memory copy of only the `marts`,
`ml` and `audit` layers. Business owners' names, emails, phone numbers and tax IDs live
in `raw`/`staging`, which are never copied in. File access is disabled and only single
`SELECT` statements run. Tests verify each rule.

To connect it, add an entry to `claude_desktop_config.json` (Windows: `%APPDATA%\Claude\`)
with your own paths, then fully quit and reopen Claude Desktop:

```json
"keystone-insurance": {
  "command": "C:\\path\\to\\commercial-insurance-insights\\.venv\\Scripts\\python.exe",
  "args": ["C:\\path\\to\\commercial-insurance-insights\\src\\mcp_server.py"]
}
```

## Getting started

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1        # macOS/Linux: source .venv/bin/activate
pip install -r requirements.txt
python src/generate_data.py      # 1. create the raw source data
python src/build_models.py       # 2. load the raw data, then build and test the warehouse with dbt
python src/train_model.py        # 3. train the retention model and score active policies
pytest                           # 4. run all tests
streamlit run src/dashboard.py   # 5. open the dashboard

# Explore with any SQL query:
python src/query.py "select industry, round(sum(incurred_losses) / sum(earned_premium), 3) as loss_ratio from marts.fct_policies group by 1 order by 2 desc"
```

## How I built this

Built AI-first with Claude as a pair programmer: it drafted code, and I ran,
reviewed, modified and tested every piece until I could explain and defend each
design decision. It reuses the architecture of my
[multifamily-insights](https://github.com/michaellawrence193/multifamily-insights)
project, applied to a different industry.
