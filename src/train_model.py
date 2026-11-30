"""
train_model.py
--------------
Trains a retention model: will this business renew its policy? Then scores
every active policy so underwriters and agencies know who is at risk.

Business question: "Which accounts are likely to leave at renewal, and what
drives it?" Replacing a lost account means paying for underwriting,
inspection and a higher new-business commission, and new accounts tend to
have more claims than long-time customers -- so keeping good accounts matters.

Steps:
    1. Load features (ml.policy_renewal_features)
    2. Split by TIME: train on older terms, test on newer ones
    3. Baseline: always guess the most common outcome
    4. Leakage demo: a feature that cheats
    5. Two honest models, compared
    6. Ceiling check: the best AUC possible, using the simulation's own formula
    7. Drivers and a what-if on the premium increase
    8. Score active policies and save the results

Run from the project root (after build_models.py):
    python src/train_model.py
"""

from pathlib import Path

import duckdb
import joblib
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, roc_auc_score
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler

import generate_data

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DB_PATH = PROJECT_ROOT / "data" / "warehouse.duckdb"
MODEL_PATH = PROJECT_ROOT / "artifacts" / "retention_model.joblib"

TEST_START_DATE = pd.Timestamp("2025-07-01")   # terms expiring on/after this date test the model

# Active policies haven't been offered a renewal premium yet. We score them
# assuming the typical market-wide increase. (Part 3's dashboard lets users change it.)
STANDARD_OFFER = 0.05

NUMERIC_FEATURES = [
    "renewal_offer_pct",
    "written_premium",
    "tenure_years",
    "is_first_term",
    "claim_count",
    "incurred_losses",
    "had_slow_claim",
    "prior_claim_count",
    "deductible",
    "liability_limit",
]
CATEGORICAL_FEATURES = ["industry", "state_code", "revenue_band"]
LABEL = "renewed"


def load_features(con) -> pd.DataFrame:
    df = con.execute("select * from ml.policy_renewal_features").df()
    df["expiration_date"] = pd.to_datetime(df["expiration_date"])
    for col in ["renewal_offer_pct", "written_premium", "incurred_losses"]:
        df[col] = df[col].astype(float)
    for col in ["is_first_term", "had_slow_claim"]:
        df[col] = df[col].astype(int)
    return df


def split_by_time(labeled: pd.DataFrame):
    """Predict the future from the past, the way the model will actually be used."""
    return (labeled[labeled.expiration_date < TEST_START_DATE],
            labeled[labeled.expiration_date >= TEST_START_DATE])


def make_pipeline(model, numeric, categorical) -> Pipeline:
    prep = ColumnTransformer([
        ("num", StandardScaler(), numeric),
        ("cat", OneHotEncoder(handle_unknown="ignore"), categorical),
    ])
    return Pipeline([("prep", prep), ("model", model)])


def evaluate(name, pipeline, train, test, numeric, categorical) -> float:
    features = numeric + categorical
    pipeline.fit(train[features], train[LABEL])
    p = pipeline.predict_proba(test[features])[:, 1]
    auc = roc_auc_score(test[LABEL], p)
    print(f"  {name:<40} AUC {auc:.3f}   accuracy {accuracy_score(test[LABEL], p >= 0.5):.1%}")
    return auc


def add_leaky_feature(df: pd.DataFrame, con) -> pd.DataFrame:
    """
    DELIBERATELY WRONG -- used only to demonstrate data leakage.
    "Rate change on the next term" only exists if the business RENEWED.
    """
    next_terms = con.execute("""
        select account_id, effective_date, rate_change_pct as next_rate_change
        from marts.fct_policies where is_renewal
    """).df()
    next_terms["effective_date"] = pd.to_datetime(next_terms["effective_date"])
    df = df.assign(next_effective=df.expiration_date + pd.Timedelta(days=1))
    df = df.merge(next_terms, left_on=["account_id", "next_effective"],
                  right_on=["account_id", "effective_date"], how="left", suffixes=("", "_next"))
    df["next_rate_change"] = df["next_rate_change"].astype(float).fillna(0)
    return df


def main():
    con = duckdb.connect(str(DB_PATH))
    df = load_features(con)
    labeled = df[df[LABEL].notna()].astype({LABEL: int})
    active = df[df[LABEL].isna()].copy()
    train, test = split_by_time(labeled)
    print(f"Training on {len(train):,} terms expiring before {TEST_START_DATE.date()}")
    print(f"Testing on  {len(test):,} terms expiring after\n")

    # --- Baseline ---------------------------------------------------------
    majority = int(train[LABEL].mean() >= 0.5)
    print("1. Baseline")
    print(f"  {'Always guess the most common outcome':<40} AUC 0.500   "
          f"accuracy {accuracy_score(test[LABEL], [majority] * len(test)):.1%}")

    # --- Leakage demo -----------------------------------------------------
    print("\n2. Leakage demo (DO NOT USE)")
    leaky = add_leaky_feature(labeled, con)
    leaky_train, leaky_test = split_by_time(leaky)
    evaluate("With next term's rate change", make_pipeline(LogisticRegression(max_iter=2000),
             NUMERIC_FEATURES + ["next_rate_change"], CATEGORICAL_FEATURES),
             leaky_train, leaky_test, NUMERIC_FEATURES + ["next_rate_change"], CATEGORICAL_FEATURES)
    print("  ^ Too good to be true. A next term only exists if the business renewed.")

    # --- Honest models ----------------------------------------------------
    print("\n3. Honest models")
    logistic = make_pipeline(LogisticRegression(max_iter=2000), NUMERIC_FEATURES, CATEGORICAL_FEATURES)
    boosted = make_pipeline(HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, random_state=42),
                            NUMERIC_FEATURES, CATEGORICAL_FEATURES)
    auc_logistic = evaluate("Logistic regression", logistic, train, test, NUMERIC_FEATURES, CATEGORICAL_FEATURES)
    auc_boosted = evaluate("Gradient boosting", boosted, train, test, NUMERIC_FEATURES, CATEGORICAL_FEATURES)
    chosen = boosted if auc_boosted > auc_logistic + 0.02 else logistic
    print(f"  -> Using {'gradient boosting' if chosen is boosted else 'logistic regression'}")

    # --- Ceiling check ----------------------------------------------------
    # We wrote the simulation, so we know each business's TRUE renewal
    # probability. No model can rank better than the truth itself.
    true_p = test.apply(lambda r: generate_data.renewal_probability(
        r.renewal_offer_pct, r.tenure_years, bool(r.had_slow_claim), bool(r.is_first_term)), axis=1)
    ceiling = roc_auc_score(test[LABEL], true_p)
    print("\n4. Ceiling check")
    print(f"  {'Perfect knowledge (simulation formula)':<40} AUC {ceiling:.3f}")
    print(f"  Our model reaches {max(auc_logistic, auc_boosted) / ceiling:.0%} of the best possible.")

    # --- Drivers ----------------------------------------------------------
    print("\n5. What drives renewal (logistic regression, strongest first)")
    names = logistic.named_steps["prep"].get_feature_names_out()
    coefs = pd.Series(logistic.named_steps["model"].coef_[0], index=names)
    for name, value in coefs.reindex(coefs.abs().sort_values(ascending=False).index).head(8).items():
        direction = "more likely to renew" if value > 0 else "less likely to renew"
        print(f"  {name.split('__')[1]:<28} {value:+.2f}  ({direction})")

    features = NUMERIC_FEATURES + CATEGORICAL_FEATURES
    print("\n6. What-if: average renewal probability for active policies")
    for offer in [0.0, 0.05, 0.10, 0.15]:
        p = chosen.predict_proba(active.assign(renewal_offer_pct=offer)[features])[:, 1].mean()
        print(f"  {offer:>4.0%} increase offered -> {p:.1%} expected to renew")

    # --- Score active policies --------------------------------------------
    active["renewal_offer_pct"] = STANDARD_OFFER
    active["p_renew"] = chosen.predict_proba(active[features])[:, 1].round(3)
    active["risk_tier"] = pd.cut(active["p_renew"], bins=[0, 0.70, 0.80, 1],
                                 labels=["High", "Medium", "Low"], include_lowest=True).astype(str)
    scores = active[["policy_id", "account_id", "agency_id", "industry", "expiration_date",
                     "written_premium", "tenure_years", "claim_count", "p_renew", "risk_tier"]]
    con.register("scores_df", scores)
    con.execute("create or replace table ml.retention_scores as select * from scores_df")
    con.close()

    MODEL_PATH.parent.mkdir(exist_ok=True)
    joblib.dump(chosen, MODEL_PATH)
    print(f"\n7. Scored {len(scores):,} active policies (assuming a {STANDARD_OFFER:.0%} increase)")
    print(scores["risk_tier"].value_counts().reindex(["High", "Medium", "Low"]).to_string())
    print(f"\nScores saved to ml.retention_scores; model saved to {MODEL_PATH.name}")


if __name__ == "__main__":
    main()
