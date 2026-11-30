"""
generate_data.py
----------------
Creates a realistic (but fictional) book of small-business insurance for
"Keystone Mutual", an insurer that sells Business Owner's Policies (BOPs:
property + general liability for small businesses) through independent
insurance agencies. The CSVs in data/raw/ play the role of exports from a
policy administration system -- the source data an analytics engineer
starts from.

Tables produced (and the GRAIN of each -- what one row represents):
    agencies.csv           one row per independent agency that sells policies
    accounts.csv           one row per insured business
    policies.csv           one row per 12-month policy term
    claims.csv             one row per claim (a reported loss)
    acquisition_costs.csv  one row per cost line item to win a new account
    claim_transactions.csv one row per change to a claim: reserve set, payment, revision, close

Real source data is never clean, so we deliberately plant problems
(see plant_data_quality_issues). The tests must catch every one.

Run it from the project root:
    python src/generate_data.py
"""

import json
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
from faker import Faker

# A fixed seed makes the random data identical on every run and every machine.
SEED = 42
rng = np.random.default_rng(SEED)
fake = Faker()
Faker.seed(SEED)

AS_OF_DATE = date(2026, 10, 1)      # the data's "today"
BOOK_START = date(2021, 1, 1)       # first policies in the export start during 2021
N_ACCOUNT_SLOTS = 1200              # size of the book: lapsed accounts get replaced

OUTPUT_DIR = Path(__file__).resolve().parent.parent / "data" / "raw"


# ---------------------------------------------------------------------------
# Reference data
# ---------------------------------------------------------------------------
INDUSTRIES = {
    # industry: (share of book, base annual premium, claims per year, average claim size,
    #            likely causes of loss)
    "Restaurant":             (0.18, 4200, 0.30,  9000, ["Fire", "Slip and fall", "Equipment breakdown", "Water damage"]),
    "Retail store":           (0.20, 2600, 0.18,  7000, ["Theft", "Slip and fall", "Water damage"]),
    "Office / professional":  (0.22, 1400, 0.08,  6000, ["Water damage", "Theft", "Slip and fall"]),
    "Contractor":             (0.15, 5200, 0.25, 14000, ["Third-party injury", "Theft", "Equipment breakdown"]),
    "Auto repair":            (0.10, 4800, 0.22, 11000, ["Fire", "Third-party injury", "Theft"]),
    "Salon / spa":            (0.15, 1900, 0.15,  5000, ["Slip and fall", "Water damage", "Equipment breakdown"]),
}

STATES = {
    # state: (share of book, premium factor, claim frequency factor, sample cities)
    "SC": (0.20, 1.00, 1.00, ["Charleston", "Columbia", "Greenville"]),
    "GA": (0.25, 1.05, 1.05, ["Atlanta", "Savannah", "Augusta"]),
    "NC": (0.20, 0.95, 0.95, ["Raleigh", "Charlotte", "Durham"]),
    "TX": (0.20, 1.10, 1.10, ["Austin", "Dallas", "Houston"]),
    "FL": (0.15, 1.25, 1.20, ["Tampa", "Orlando", "Jacksonville"]),
}

DEDUCTIBLES = {1000: 1.00, 2500: 0.92, 5000: 0.85}   # higher deductible = lower premium


# ---------------------------------------------------------------------------
# 1. Agencies
# ---------------------------------------------------------------------------
def make_agencies() -> pd.DataFrame:
    rows = []
    for i in range(1, 13):
        state = str(rng.choice(list(STATES), p=[s[0] for s in STATES.values()]))
        rows.append({
            "agency_id": f"AG{i:02d}",
            "agency_name": f"{fake.last_name()} {rng.choice(['Insurance Group', 'Insurance Agency', 'Risk Partners'])}",
            "state": state,
            # Agencies earn a higher commission for bringing in a new account than for renewing one
            "new_business_commission_pct": round(float(rng.uniform(0.14, 0.18)), 3),
            "renewal_commission_pct": round(float(rng.uniform(0.09, 0.12)), 3),
        })
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# 2. Accounts (the insured businesses)
# ---------------------------------------------------------------------------
def new_account(account_rows: list, agencies: pd.DataFrame, first_effective: date) -> dict:
    industry = str(rng.choice(list(INDUSTRIES), p=[v[0] for v in INDUSTRIES.values()]))
    state = str(rng.choice(list(STATES), p=[v[0] for v in STATES.values()]))
    # Accounts usually come through an agency in their own state
    local = agencies[agencies.state == state]
    agency_id = str(rng.choice(local.agency_id if len(local) else agencies.agency_id))
    revenue = int(np.clip(rng.lognormal(13.3, 0.7), 150_000, 8_000_000) // 1000 * 1000)
    owner_first, owner_last = fake.first_name(), fake.last_name()
    account = {
        "account_id": f"A{len(account_rows) + 1:05d}",
        "business_name": fake.company(),
        "industry": industry,
        "city": str(rng.choice(STATES[state][3])),
        "state": state,
        "agency_id": agency_id,
        "annual_revenue": revenue,
        "employees": int(max(1, revenue / rng.uniform(90_000, 160_000))),
        "years_in_business": int(rng.integers(1, 30)),
        # Contact and tax details are sensitive: they stay out of the marts
        "owner_name": f"{owner_first} {owner_last}",
        "owner_email": f"{owner_first.lower()}.{owner_last.lower()}@example.com",
        "owner_phone": fake.numerify("###-###-####"),
        "tax_id": fake.numerify("##-#######"),
        "first_policy_date": first_effective,   # first policy in this export
        "customer_since": None,                  # when they first became a customer (set below)
    }
    account_rows.append(account)
    # Hidden "risk quality": some businesses are simply more claim-prone.
    # Never stored -- the model and analysts only see its effects (claims).
    account["_risk"] = float(rng.gamma(4, 0.25))   # mean 1.0
    return account


def base_premium(account: dict, deductible: int) -> float:
    _, base, _, _, _ = INDUSTRIES[account["industry"]]
    size = (account["annual_revenue"] / 1_000_000) ** 0.5
    return base * STATES[account["state"]][1] * size * DEDUCTIBLES[deductible]


# ---------------------------------------------------------------------------
# 3. Policies + claims
# ---------------------------------------------------------------------------
# Each "slot" in the book holds one account at a time. We step forward one
# 12-month term at a time: claims happen during the term, then the account
# is offered a renewal premium and either RENEWS, LAPSES (takes its business
# elsewhere), or the policy is CANCELLED mid-term (business closed, etc.).
# A lapsed or cancelled account is replaced by a new one after a while --
# the agency has to go out and win new business.
#
# The renewal decision follows hidden rules (renewal_probability) that the
# Part 2 model will try to rediscover from the data alone.

def renewal_probability(offer_pct: float, tenure_years: float, slow_claim: bool,
                        first_renewal: bool) -> float:
    p = 0.86
    p -= offer_pct * 2.2                     # bigger increases push accounts to shop around
    p += min(tenure_years, 6) * 0.015        # long-time customers are loyal
    p -= 0.10 if slow_claim else 0           # a slow claim experience sours the relationship
    p -= 0.06 if first_renewal else 0        # new accounts are the most likely to leave
    return float(np.clip(p, 0.20, 0.98))


def renewal_offer(had_large_claim: bool, claim_count: int) -> float:
    """The premium change offered at renewal: a market-wide trend, plus a
    surcharge for accounts with recent losses."""
    offer = rng.normal(0.05, 0.025)
    offer += 0.08 if had_large_claim else 0
    offer += 0.03 * max(claim_count - 1, 0)
    return round(float(np.clip(offer, -0.05, 0.30)), 4)


# Claims that happened but weren't reported by the as-of date ("IBNR": incurred
# but not reported). They're NOT in the export -- just like real life -- but we
# record them in an answer key so the IBNR estimate can be checked against the truth.
# Separate random generator, so recording them doesn't change any other data.
UNREPORTED_CLAIMS = []
ibnr_rng = np.random.default_rng(SEED + 200)


def make_claims_for_term(account: dict, policy_id: str, start: date, end: date,
                         claim_rows: list) -> list:
    industry = INDUSTRIES[account["industry"]]
    freq = industry[2] * STATES[account["state"]][2] * account["_risk"] \
        * (account["annual_revenue"] / 1_000_000) ** 0.3
    term_days = (end - start).days + 1
    claims = []
    for _ in range(rng.poisson(freq * term_days / 365)):
        cause = str(rng.choice(industry[4]))
        loss_date = start + timedelta(days=int(rng.integers(0, term_days)))
        report_lag = int(rng.exponential(30 if cause == "Third-party injury" else 6))
        reported = loss_date + timedelta(days=report_lag)
        if reported >= AS_OF_DATE:
            # Not reported yet as of the export: an IBNR claim
            severity = float(ibnr_rng.lognormal(np.log(industry[3]) - 0.5, 1.0))
            UNREPORTED_CLAIMS.append({
                "policy_id": policy_id, "loss_date": loss_date, "reported_date": reported,
                "ultimate": 0.0 if ibnr_rng.random() < 0.06 else round(severity, 2)})
            continue
        severity = float(rng.lognormal(np.log(industry[3]) - 0.5, 1.0))
        days_to_close = int(rng.gamma(2, 45 if cause == "Third-party injury" else 25))
        closed = reported + timedelta(days=days_to_close)
        denied = rng.random() < 0.06
        is_open = closed >= AS_OF_DATE
        paid = 0.0 if denied else round(severity * (rng.uniform(0.2, 0.7) if is_open else 1.0), 2)
        reserve = round(max(severity - paid, 0) * rng.uniform(0.8, 1.3), 2) if is_open and not denied else 0.0
        claim = {
            "claim_id": None,           # assigned after sorting, below
            "policy_id": policy_id,     # foreign key -> policies
            "account_id": account["account_id"],
            "cause_of_loss": cause,
            "loss_date": loss_date,
            "reported_date": reported,
            "closed_date": None if is_open else closed,
            "claim_status": "Open" if is_open else ("Closed - no payment" if denied else "Closed - paid"),
            "paid_amount": paid,
            "reserve_amount": reserve,  # estimate of what's still to be paid on open claims
            "true_ultimate": 0.0 if denied else round(severity, 2),  # true final cost (hidden)
        }
        claim_rows.append(claim)
        claims.append(claim)
    return claims


def make_book(agencies: pd.DataFrame):
    account_rows, policy_rows, claim_rows = [], [], []

    for _ in range(N_ACCOUNT_SLOTS):
        effective = BOOK_START + timedelta(days=int(rng.integers(0, 365)))
        account = new_account(account_rows, agencies, effective)
        # Accounts already on the books in 2021 have some prior history with us
        prior_years = int(rng.integers(0, 8))
        tenure_start = effective - timedelta(days=365 * prior_years)
        account["customer_since"] = tenure_start
        deductible = int(rng.choice(list(DEDUCTIBLES), p=[0.5, 0.35, 0.15]))
        premium = base_premium(account, deductible) * rng.uniform(0.9, 1.1)
        rate_change = None

        while effective < AS_OF_DATE:
            expiration = effective + timedelta(days=364)
            policy_id = f"POL{len(policy_rows) + 1:06d}"
            is_renewal = effective > tenure_start
            policy = {
                "policy_id": policy_id,
                "account_id": account["account_id"],        # foreign key -> accounts
                "effective_date": effective,
                "expiration_date": expiration,
                "written_premium": round(premium, 2),
                "deductible": deductible,
                "property_limit": int(round(account["annual_revenue"] * rng.uniform(0.3, 0.6), -4)),
                "liability_limit": 2_000_000 if account["annual_revenue"] > 1_500_000 else 1_000_000,
                "is_renewal": bool(is_renewal),
                "rate_change_pct": rate_change,             # vs. the prior term (null for new business)
                "renewal_offer_pct": None,                  # premium change offered for the NEXT term
                "cancel_date": None,
                "policy_status": None,
            }
            policy_rows.append(policy)

            # Some businesses close or stop paying mid-term
            if rng.random() < 0.035:
                cancel = effective + timedelta(days=int(rng.integers(30, 330)))
                if cancel < AS_OF_DATE:
                    make_claims_for_term(account, policy_id, effective, cancel, claim_rows)
                    policy["cancel_date"] = cancel
                    policy["policy_status"] = "Cancelled"
                    effective = cancel
                    stop = True
                else:
                    stop = False
            else:
                stop = False

            if not stop:
                term_end = min(expiration, AS_OF_DATE - timedelta(days=1))
                claims = make_claims_for_term(account, policy_id, effective, term_end, claim_rows)
                if expiration >= AS_OF_DATE:
                    policy["policy_status"] = "Active"
                    break

                # The term has ended: offer a renewal premium, and the account decides
                incurred = sum(c["paid_amount"] + c["reserve_amount"] for c in claims)
                slow = any(((c["closed_date"] or AS_OF_DATE) - c["reported_date"]).days > 120 for c in claims)
                offer = renewal_offer(incurred > 25_000, len(claims))
                policy["renewal_offer_pct"] = offer
                tenure_years = (expiration - tenure_start).days / 365
                p = renewal_probability(offer, tenure_years, slow, first_renewal=not is_renewal)

                if rng.random() < p:
                    policy["policy_status"] = "Renewed"
                    premium *= 1 + offer
                    rate_change = offer
                    effective = expiration + timedelta(days=1)
                    continue
                policy["policy_status"] = "Lapsed"
                effective = expiration + timedelta(days=1)

            # The account is gone. The agency wins a replacement after 1-5 months.
            effective = effective + timedelta(days=int(rng.integers(30, 150)))
            if effective >= AS_OF_DATE:
                break
            account = new_account(account_rows, agencies, effective)
            tenure_start = effective
            account["customer_since"] = tenure_start
            deductible = int(rng.choice(list(DEDUCTIBLES), p=[0.5, 0.35, 0.15]))
            premium = base_premium(account, deductible) * rng.uniform(0.9, 1.1)
            rate_change = None

    accounts = pd.DataFrame(account_rows).drop(columns="_risk")
    policies = pd.DataFrame(policy_rows)
    claims = pd.DataFrame(claim_rows).sort_values("reported_date").reset_index(drop=True)
    claims["claim_id"] = [f"CLM{i:06d}" for i in range(1, len(claims) + 1)]
    return accounts, policies, claims


# ---------------------------------------------------------------------------
# 4. Acquisition costs
# ---------------------------------------------------------------------------
# Winning a new account costs more than keeping one: underwriting review,
# a property inspection, and incentives paid to the agency. (Commissions are
# a percent of premium and live on the agencies table.)
acq_rng = np.random.default_rng(SEED + 100)

def make_acquisition_costs(policies: pd.DataFrame) -> pd.DataFrame:
    new_business = policies[~policies.is_renewal & (policies.effective_date >= date(2022, 1, 1))]
    rows = []
    for pol in new_business.itertuples():
        lines = [("Underwriting review", acq_rng.uniform(120, 260)),
                 ("Marketing & quoting", acq_rng.uniform(80, 220))]
        if acq_rng.random() < 0.6:
            lines.append(("Property inspection", acq_rng.uniform(150, 350)))
        if acq_rng.random() < 0.3:
            lines.append(("Agency incentive", acq_rng.uniform(150, 400)))
        for category, amount in lines:
            rows.append({
                "cost_id": None,
                "policy_id": pol.policy_id,    # the new-business policy this cost helped win
                "category": category,
                "cost_date": pol.effective_date - timedelta(days=int(acq_rng.integers(5, 40))),
                "amount": round(float(amount), 2),
            })
    df = pd.DataFrame(rows).sort_values(["cost_date", "policy_id"]).reset_index(drop=True)
    df["cost_id"] = [f"AC{i:06d}" for i in range(1, len(df) + 1)]
    return df


# ---------------------------------------------------------------------------
# 5. Claim transactions (how each claim developed over time)
# ---------------------------------------------------------------------------
# The claims table is a SNAPSHOT: what's been paid and reserved as of today.
# Behind it, every claim has a history. When it's reported, an adjuster sets
# a first estimate (the "case reserve"); payments go out; the estimate is
# revised as more is learned; finally the claim closes. Early estimates are
# usually off -- injury claims in particular tend to start too low -- so a
# period's incurred losses keep changing for months. That's "loss development".
#
# Each transaction records two amounts:
#   paid_amount     money paid out
#   reserve_change  change in the case reserve (estimate of what's still owed)
# Their running totals always end at the claim's snapshot values.
txn_rng = np.random.default_rng(SEED + 300)


def make_claim_transactions(claims: pd.DataFrame) -> pd.DataFrame:
    rows = []

    def add(claim_id, when, kind, paid, reserve_change):
        rows.append({"transaction_id": None, "claim_id": claim_id, "transaction_date": when,
                     "transaction_type": kind, "paid_amount": round(paid, 2),
                     "reserve_change": round(reserve_change, 2)})

    for c in claims.itertuples():
        start = c.reported_date
        end = c.closed_date if c.closed_date is not None and not pd.isna(c.closed_date) else AS_OF_DATE - timedelta(days=1)
        span = max((end - start).days, 0)
        ultimate = c.true_ultimate
        injury = c.cause_of_loss == "Third-party injury"

        # First estimate: injury claims typically start well below their final cost
        first_guess = ultimate * txn_rng.lognormal(np.log(0.70 if injury else 0.95), 0.35) \
            if ultimate > 0 else txn_rng.uniform(1000, 5000)
        reserve, paid_total = round(first_guess, 2), 0.0
        add(c.claim_id, start, "Reserve set", 0.0, reserve)

        # Payments spread across the claim's life (none on a denied claim)
        n_payments = 0 if c.paid_amount == 0 else int(txn_rng.integers(1, 4))
        shares = txn_rng.dirichlet(np.ones(n_payments)) if n_payments else []
        amounts = [round(c.paid_amount * w, 2) for w in shares]
        if amounts:
            amounts[-1] = round(c.paid_amount - sum(amounts[:-1]), 2)   # exact total
        days = sorted(int(txn_rng.integers(0, span + 1)) for _ in amounts)

        for amount, day in zip(amounts, days):
            when = start + timedelta(days=day)
            # Revise the estimate: closer to the truth the further along the claim is
            progress = day / span if span else 1.0
            estimate = ultimate + (first_guess - ultimate) * (1 - progress) * txn_rng.uniform(0.5, 1.0)
            new_reserve = max(estimate - paid_total, amount)
            if abs(new_reserve - reserve) >= 0.01:
                add(c.claim_id, when, "Reserve change", 0.0, new_reserve - reserve)
                reserve = round(new_reserve, 2)
            add(c.claim_id, when, "Payment", amount, -amount)      # paying reduces what's still owed
            reserve, paid_total = round(reserve - amount, 2), paid_total + amount

        # End exactly at the snapshot: closed claims have no reserve left; open ones have today's reserve
        target = 0.0 if c.claim_status != "Open" else c.reserve_amount
        if abs(target - reserve) >= 0.005:
            kind = "Close" if c.claim_status != "Open" else "Reserve change"
            when = end if c.claim_status != "Open" else start + timedelta(days=max(days, default=0))
            add(c.claim_id, when, kind, 0.0, target - reserve)
        elif c.claim_status != "Open":
            add(c.claim_id, end, "Close", 0.0, 0.0)

    df = pd.DataFrame(rows)
    df = df.sort_values(["transaction_date", "claim_id"], kind="stable").reset_index(drop=True)
    df["transaction_id"] = [f"TX{i:07d}" for i in range(1, len(df) + 1)]
    return df


def true_losses(claims: pd.DataFrame) -> pd.DataFrame:
    """Answer key: the TRUE final cost of every claim, reported or not. Used only to
    check the IBNR estimate -- never loaded into the warehouse."""
    reported = claims[["claim_id", "policy_id", "loss_date", "true_ultimate"]].rename(columns={"true_ultimate": "ultimate"})
    reported.insert(0, "status", "reported")
    unreported = pd.DataFrame(UNREPORTED_CLAIMS)[["policy_id", "loss_date", "ultimate"]]
    unreported.insert(0, "status", "not yet reported")
    unreported.insert(1, "claim_id", None)
    return pd.concat([reported, unreported], ignore_index=True)


# ---------------------------------------------------------------------------
# 6. Plant data quality problems
# ---------------------------------------------------------------------------
# Each one mirrors a real problem in insurance data. The answer key records
# exactly which records were corrupted, so the tests can prove they caught them.

def plant_data_quality_issues(accounts, policies, claims):
    issues, answer_key = [], {}

    # (a) Duplicate rows: policies exported twice
    dupes = policies.sample(5, random_state=SEED)
    policies = pd.concat([policies, dupes], ignore_index=True)
    answer_key["duplicate_policies"] = sorted(dupes.policy_id)
    issues.append(f"5 duplicated policy rows: {answer_key['duplicate_policies']}")

    # (b) Orphan foreign key: claims pointing at a policy that doesn't exist
    orphan_idx = claims.sample(3, random_state=SEED + 1).index
    claims.loc[orphan_idx, "policy_id"] = "POL999999"
    answer_key["orphan_policy_claims"] = sorted(claims.loc[orphan_idx, "claim_id"])
    issues.append(f"3 claims referencing non-existent policy POL999999: {answer_key['orphan_policy_claims']}")

    # (c) Coverage problem: loss happened outside the policy period. In insurance this
    #     matters a lot -- the policy doesn't cover it, so it shouldn't count against it.
    outside_idx = claims.drop(index=orphan_idx).sample(4, random_state=SEED + 2).index
    claims.loc[outside_idx, "loss_date"] = (
        pd.to_datetime(claims.loc[outside_idx, "loss_date"]) - pd.Timedelta(days=400)).dt.date
    answer_key["loss_outside_policy_period_claims"] = sorted(claims.loc[outside_idx, "claim_id"])
    issues.append(f"4 claims with a loss date outside the policy period: {answer_key['loss_outside_policy_period_claims']}")

    # (d) Impossible dates: policy expires before it starts
    idx = policies.drop_duplicates("policy_id").sample(3, random_state=SEED + 3).index
    policies.loc[idx, "expiration_date"] = (pd.to_datetime(policies.loc[idx, "effective_date"]) - pd.Timedelta(days=10)).dt.date
    answer_key["expiration_before_effective_policies"] = sorted(policies.loc[idx, "policy_id"])
    issues.append(f"3 policies expiring before they start: {answer_key['expiration_before_effective_policies']}")

    # (e) Invalid values: $0 and negative premiums
    idx = policies.drop_duplicates("policy_id").drop(index=idx, errors="ignore").sample(3, random_state=SEED + 4).index
    policies.loc[idx, "written_premium"] = [0, -2150.00, 0]
    answer_key["invalid_premium_policies"] = sorted(policies.loc[idx, "policy_id"])
    issues.append(f"3 policies with $0 or negative premium: {answer_key['invalid_premium_policies']}")

    # (f) Missing values: owner email never collected
    idx = accounts.sample(25, random_state=SEED + 5).index
    accounts.loc[idx, "owner_email"] = None
    answer_key["missing_email_accounts"] = sorted(accounts.loc[idx, "account_id"])
    issues.append("25 accounts with missing owner email")

    # (g) Inconsistent formatting: state written different ways
    idx = accounts[accounts.state.isin(["FL", "TX"])].sample(6, random_state=SEED + 6).index
    accounts.loc[idx, "state"] = accounts.loc[idx, "state"].map({"FL": "fl", "TX": "Texas"})
    answer_key["nonstandard_state_accounts"] = sorted(accounts.loc[idx, "account_id"])
    issues.append("6 accounts with non-standard state codes ('fl', 'Texas')")

    # (h) Logically impossible: claim closed before it was reported
    # (pick claims not already corrupted above, so each has exactly one problem)
    closed = claims[claims.closed_date.notna()].drop(index=orphan_idx.union(outside_idx), errors="ignore")
    idx = closed.sample(4, random_state=SEED + 7).index
    claims.loc[idx, "closed_date"] = (pd.to_datetime(claims.loc[idx, "reported_date"]) - pd.Timedelta(days=5)).dt.date
    answer_key["closed_before_reported_claims"] = sorted(claims.loc[idx, "claim_id"])
    issues.append(f"4 claims closed before they were reported: {answer_key['closed_before_reported_claims']}")

    return accounts, policies, claims, issues, answer_key


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------
def main():
    print("Generating Keystone Mutual's book of business...")
    agencies = make_agencies()
    accounts, policies, claims = make_book(agencies)
    acquisition_costs = make_acquisition_costs(policies)   # from policies BEFORE issues are planted
    claim_transactions = make_claim_transactions(claims)    # from claims BEFORE issues are planted
    answer_losses = true_losses(claims)

    accounts, policies, claims, issues, answer_key = plant_data_quality_issues(accounts, policies, claims)

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    tables = {
        "agencies": agencies,
        "accounts": accounts,
        "policies": policies,
        "claims": claims,
        "acquisition_costs": acquisition_costs,
        "claim_transactions": claim_transactions,
    }
    tables["claims"] = tables["claims"].drop(columns="true_ultimate")     # the truth stays hidden
    for name, df in tables.items():
        df.to_csv(OUTPUT_DIR / f"{name}.csv", index=False)
        print(f"  {name + '.csv':<22} {len(df):>6,} rows")

    (OUTPUT_DIR / "_planted_issues.txt").write_text("\n".join(issues) + "\n")
    (OUTPUT_DIR / "_planted_issues.json").write_text(json.dumps(answer_key, indent=2))
    answer_losses.to_csv(OUTPUT_DIR / "_true_ultimate_losses.csv", index=False)
    print(f"\nPlanted {len(issues)} kinds of data quality issues (see data/raw/_planted_issues.txt)")
    print(f"Data written to {OUTPUT_DIR}")


if __name__ == "__main__":
    main()
