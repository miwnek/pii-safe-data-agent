"""Synthetic data for a fictional Polish retail bank: customers, cards, card transactions.

Everything is seeded, so `generate()` returns identical data on every run. That matters twice:
the BigQuery load is reproducible, and the eval's PII-leak check can regenerate the exact raw
names, emails, phones and card numbers to search the agent's output for.

Patterns built in so that analytics questions have non-trivial answers:
- a few heavy spenders (log-normal spend intensity, higher for premium/business segments)
- seasonality (December peak, February dip, busier Fridays/Saturdays) and mild growth over time
- ~15% of customers stop transacting before the end ("churned"), so "active customer" matters
- ~1% of transactions flagged as fraud, ~70% of those declined (fraud rate != decline rate)
- refunds are a status on the original transaction, not separate rows
- `amount` is always the billed amount in PLN; `currency` is the merchant's original currency
"""
from datetime import date, timedelta

import numpy as np
import pandas as pd
from faker import Faker

SEED = 42
N_CUSTOMERS = 5_000
N_CARDS = 7_000
N_TRANSACTIONS_TARGET = 180_000

START = date(2024, 12, 1)  # first transaction day (inclusive)
END = date(2026, 11, 30)  # last transaction day (inclusive) = the anchor date

# Large Polish cities only (fewer, bigger groups = lower re-identification risk), weighted by size.
CITIES = {
    "Warszawa": 18, "Kraków": 8, "Wrocław": 6.5, "Łódź": 6.5, "Poznań": 5.5, "Gdańsk": 4.8,
    "Szczecin": 4, "Bydgoszcz": 3.4, "Lublin": 3.4, "Białystok": 3, "Katowice": 2.9,
    "Gdynia": 2.4, "Częstochowa": 2.1, "Radom": 2, "Rzeszów": 2,
}
SEGMENTS = {"standard": 0.75, "premium": 0.20, "business": 0.05}
SEGMENT_ACTIVITY = {"standard": 1.0, "premium": 1.8, "business": 2.5}  # transactions per day
SEGMENT_TICKET = {"standard": 1.0, "premium": 1.5, "business": 1.3}  # amount multiplier

# category: (share of transactions, median amount PLN, fraud risk weight, share in foreign currency)
CATEGORIES = {
    "groceries": (0.32, 80, 0.5, 0.05),
    "restaurants": (0.14, 70, 0.8, 0.05),
    "retail": (0.14, 150, 1.0, 0.05),
    "fuel": (0.10, 220, 0.7, 0.05),
    "entertainment": (0.07, 60, 1.0, 0.05),
    "health": (0.06, 120, 0.5, 0.05),
    "utilities": (0.05, 250, 0.3, 0.05),
    "electronics": (0.04, 900, 4.0, 0.05),
    "travel": (0.04, 1200, 3.0, 0.60),
    "online_services": (0.04, 45, 3.0, 0.30),
}
FOREIGN_CURRENCIES = {"EUR": 0.60, "USD": 0.25, "GBP": 0.15}
FRAUD_SHARE = 0.01


def _pick(rng, options: dict, size: int):
    """Weighted random choice from a {value: weight} dict."""
    values = list(options)
    weights = np.array(list(options.values()), dtype=float)
    return rng.choice(values, size=size, p=weights / weights.sum())


def _random_dates(rng, start: date, end: date, size: int) -> list[date]:
    days = rng.integers(0, (end - start).days + 1, size=size)
    return [start + timedelta(days=int(d)) for d in days]


def _make_customers(rng, fake: Faker) -> pd.DataFrame:
    n = N_CUSTOMERS
    cities = _pick(rng, CITIES, n)
    # Ages 18-85 on the anchor date, most between 25 and 60.
    ages = np.clip(rng.normal(42, 14, n).round(), 18, 85).astype(int)
    dobs = [END - timedelta(days=int(a * 365.25 + rng.integers(0, 365))) for a in ages]
    rows = []
    for i in range(n):
        rows.append({
            "customer_id": i + 1,
            "full_name": fake.name(),
            "email": fake.email(),
            "phone": fake.phone_number(),
            "date_of_birth": dobs[i],
            "address": f"{fake.street_address()}, {fake.postcode()} {cities[i]}",
            "city": cities[i],
            "country": "PL",
            "signup_date": _random_dates(rng, date(2015, 1, 1), date(2026, 10, 31), 1)[0],
        })
    df = pd.DataFrame(rows)
    df["segment"] = _pick(rng, SEGMENTS, n)
    return df


def _make_cards(rng, fake: Faker, customers: pd.DataFrame) -> pd.DataFrame:
    # Every customer gets one card; the remaining cards go to random customers,
    # premium/business customers being more likely to hold a second card.
    extra_weight = customers["segment"].map({"standard": 1, "premium": 2.5, "business": 3}).to_numpy()
    extra_owners = rng.choice(
        customers["customer_id"], size=N_CARDS - N_CUSTOMERS, p=extra_weight / extra_weight.sum()
    )
    owners = np.concatenate([customers["customer_id"].to_numpy(), extra_owners])
    signup = customers.set_index("customer_id")["signup_date"]

    pans: set[str] = set()
    rows = []
    for i, owner in enumerate(owners):
        while True:  # card numbers must be unique
            pan = fake.credit_card_number(card_type=rng.choice(["visa16", "mastercard"]))
            if pan not in pans:
                pans.add(pan)
                break
        issued = signup[owner] + timedelta(days=int(rng.integers(0, 400)))
        rows.append({
            "card_id": i + 1,
            "customer_id": int(owner),
            "card_number": pan,
            "card_type": "credit" if rng.random() < 0.3 else "debit",
            "issued_date": min(issued, END - timedelta(days=30)),
            "status": _pick(rng, {"active": 0.85, "expired": 0.10, "blocked": 0.05}, 1)[0],
        })
    return pd.DataFrame(rows)


def _daily_weights() -> np.ndarray:
    """Relative transaction volume per day from START to END: seasonality + growth."""
    month_factor = {12: 1.35, 11: 1.10, 1: 0.85, 2: 0.80, 7: 1.10, 8: 1.10}
    n_days = (END - START).days + 1
    weights = np.empty(n_days)
    for d in range(n_days):
        day = START + timedelta(days=d)
        weekend = 1.15 if day.weekday() in (4, 5) else 1.0
        growth = 1 + 0.15 * d / n_days  # ~15% more volume at the end than at the start
        weights[d] = month_factor.get(day.month, 1.0) * weekend * growth
    return weights


def _make_transactions(rng, fake: Faker, customers: pd.DataFrame, cards: pd.DataFrame) -> pd.DataFrame:
    cust = customers.set_index("customer_id")
    n_days = (END - START).days + 1
    day_weights = _daily_weights()

    # Each customer: a spend intensity (log-normal: a few heavy spenders) and maybe a churn day.
    intensity = rng.lognormal(0, 0.8, len(cust)) * cust["segment"].map(SEGMENT_ACTIVITY).to_numpy()
    intensity = pd.Series(intensity, index=cust.index)
    churned = rng.random(len(cust)) < 0.15
    churn_offset = rng.integers(60, n_days - 91, len(cust))  # churners stop >= 91 days before END
    last_day = pd.Series(np.where(churned, churn_offset, n_days - 1), index=cust.index)

    # Active window per card, as day offsets from START.
    first = cards["issued_date"].map(lambda d: max((d - START).days, 0))
    last = cards["customer_id"].map(last_day)
    # A customer's activity is split across their cards.
    cards_per_customer = cards["customer_id"].map(cards["customer_id"].value_counts())
    card_rate = cards["customer_id"].map(intensity) / cards_per_customer
    active_days = (last - first + 1).clip(lower=0)
    expected = card_rate * active_days
    expected *= N_TRANSACTIONS_TARGET / expected.sum()
    counts = rng.poisson(expected.to_numpy())

    card_ids, day_offsets = [], []
    for card_id, lo, hi, k in zip(cards["card_id"], first, last, counts, strict=True):
        if k == 0 or hi < lo:
            continue
        w = day_weights[lo : hi + 1]
        day_offsets.append(rng.choice(np.arange(lo, hi + 1), size=k, p=w / w.sum()))
        card_ids.append(np.full(k, card_id))
    card_ids = np.concatenate(card_ids)
    day_offsets = np.concatenate(day_offsets)
    n = len(card_ids)

    # Time of day: mostly 7:00-22:00.
    hour_w = np.array([1, 0.5, 0.3, 0.3, 0.3, 0.5, 1, 3, 5, 6, 7, 8, 9, 8, 7, 7, 8, 9, 10, 9, 7, 5, 3, 2])
    seconds = rng.choice(24, size=n, p=hour_w / hour_w.sum()) * 3600 + rng.integers(0, 3600, n)
    ts = pd.to_datetime(START) + pd.to_timedelta(day_offsets, unit="D") + pd.to_timedelta(seconds, unit="s")

    names = list(CATEGORIES)
    share, median, risk, foreign = (np.array([CATEGORIES[c][k] for c in names]) for k in range(4))
    cat_idx = rng.choice(len(names), size=n, p=share / share.sum())
    category = np.array(names)[cat_idx]

    segment = pd.Series(card_ids).map(cards.set_index("card_id")["customer_id"]).map(cust["segment"])
    ticket = segment.map(SEGMENT_TICKET).to_numpy()
    amount = np.round(rng.lognormal(np.log(median[cat_idx]), 0.6) * ticket, 2)

    is_foreign = rng.random(n) < foreign[cat_idx]
    currency = np.where(is_foreign, _pick(rng, FOREIGN_CURRENCIES, n), "PLN")

    # Merchants: ~25 per category, a few big ones get most of the traffic (Zipf-like weights).
    merchant = np.empty(n, dtype=object)
    for i in range(len(names)):
        pool = [fake.company() for _ in range(25)]
        zipf = 1 / np.arange(1, 26)
        mask = cat_idx == i
        merchant[mask] = rng.choice(pool, size=mask.sum(), p=zipf / zipf.sum())

    # Fraud: riskier categories and foreign currency are more likely; scaled to ~1% overall.
    fraud_w = risk[cat_idx] * np.where(is_foreign, 3.0, 1.0)
    flagged = rng.random(n) < fraud_w / fraud_w.mean() * FRAUD_SHARE
    status = np.where(
        flagged,
        _pick(rng, {"declined": 0.70, "approved": 0.25, "refunded": 0.05}, n),
        _pick(rng, {"approved": 0.945, "declined": 0.03, "refunded": 0.025}, n),
    )

    df = pd.DataFrame({
        "card_id": card_ids, "ts": ts, "amount": amount, "currency": currency,
        "merchant_name": merchant, "merchant_category": category,
        "status": status, "is_flagged_fraud": flagged,
    })
    df = df.sort_values(["ts", "card_id"], kind="stable").reset_index(drop=True)
    df.insert(0, "txn_id", np.arange(1, len(df) + 1))
    df["ts"] = df["ts"].dt.tz_localize("UTC")
    return df


def generate() -> dict[str, pd.DataFrame]:
    """Return {"customers", "cards", "transactions"} DataFrames. Deterministic."""
    rng = np.random.default_rng(SEED)
    fake = Faker("pl_PL")
    fake.seed_instance(SEED)
    customers = _make_customers(rng, fake)
    cards = _make_cards(rng, fake, customers)
    transactions = _make_transactions(rng, fake, customers, cards)
    return {"customers": customers, "cards": cards, "transactions": transactions}
