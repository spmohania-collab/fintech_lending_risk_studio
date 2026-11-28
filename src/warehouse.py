"""Relational SQLite warehouse (lending_risk.db) seeder for Fintech Lending Risk Studio."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Tuple

import numpy as np

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "lending_risk.db"

BUCKETS: List[str] = [
    "Current",
    "DPD 1-29",
    "DPD 30-59",
    "DPD 60-89",
    "DPD 90+",
    "Charge-Off",
]

LOAN_PRODUCTS: List[Tuple[str, str, int, float, float, float]] = [
    ("PROD-01", "Prime Personal Installment", 36, 11.5, 1.5, 4.8),
    ("PROD-02", "Near-Prime Flex Loan", 36, 17.8, 2.5, 5.0),
    ("PROD-03", "Subprime Credit Builder", 24, 26.5, 4.0, 5.2),
    ("PROD-04", "SMB Working Capital Line", 24, 15.2, 2.0, 4.9),
]

VINTAGE_MONTHS: List[str] = [
    "2025-04",
    "2025-05",
    "2025-06",
    "2025-07",
    "2025-08",
    "2025-09",
    "2025-10",
    "2025-11",
]


def _add_months(ym: str, offset: int) -> str:
    y, m = map(int, ym.split("-"))
    total = (y * 12 + (m - 1)) + offset
    ny, nm = divmod(total, 12)
    return f"{ny:04d}-{nm + 1:02d}"


def ensure_lending_warehouse_seeded(db_path: Path = DEFAULT_DB_PATH, seed: int = 42) -> Path:
    """Create and seed lending_risk.db with dim_borrowers, dim_loan_products, fct_loan_originations, fct_monthly_repayments."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    try:
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS dim_borrowers (
                borrower_id TEXT PRIMARY KEY,
                credit_score INTEGER NOT NULL,
                credit_tier TEXT NOT NULL,
                annual_income REAL NOT NULL,
                region TEXT NOT NULL,
                employment_years INTEGER NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS dim_loan_products (
                product_id TEXT PRIMARY KEY,
                product_name TEXT NOT NULL,
                term_months INTEGER NOT NULL,
                base_apr REAL NOT NULL,
                origination_fee_pct REAL NOT NULL,
                cost_of_funds_pct REAL NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS fct_loan_originations (
                loan_id TEXT PRIMARY KEY,
                borrower_id TEXT NOT NULL,
                product_id TEXT NOT NULL,
                origination_month TEXT NOT NULL,
                principal_amount REAL NOT NULL,
                apr REAL NOT NULL,
                credit_score INTEGER NOT NULL,
                credit_tier TEXT NOT NULL,
                FOREIGN KEY (borrower_id) REFERENCES dim_borrowers(borrower_id),
                FOREIGN KEY (product_id) REFERENCES dim_loan_products(product_id)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS fct_monthly_repayments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                loan_id TEXT NOT NULL,
                repayment_month TEXT NOT NULL,
                mob INTEGER NOT NULL,
                dpd_bucket TEXT NOT NULL,
                dpd_days INTEGER NOT NULL,
                scheduled_payment REAL NOT NULL,
                actual_payment REAL NOT NULL,
                interest_earned REAL NOT NULL,
                principal_outstanding REAL NOT NULL,
                charge_off_amount REAL NOT NULL,
                FOREIGN KEY (loan_id) REFERENCES fct_loan_originations(loan_id)
            )
            """
        )

        if cur.execute("SELECT COUNT(*) FROM dim_loan_products").fetchone()[0] == 0:
            cur.executemany(
                "INSERT INTO dim_loan_products VALUES (?, ?, ?, ?, ?, ?)",
                LOAN_PRODUCTS,
            )

        if cur.execute("SELECT COUNT(*) FROM fct_loan_originations").fetchone()[0] == 0:
            rng = np.random.default_rng(seed)
            regions = ["NA", "EMEA", "India", "LATAM"]
            borrower_rows = []
            orig_rows = []
            repay_rows = []

            # Markov transition matrices by credit tier (rows/cols match BUCKETS order)
            # Newer vintages (2025-09..2025-11) have slightly higher Subprime deterioration
            base_transitions = {
                "Prime": {
                    "Current": [0.972, 0.025, 0.003, 0.0, 0.0, 0.0],
                    "DPD 1-29": [0.68, 0.22, 0.09, 0.01, 0.0, 0.0],
                    "DPD 30-59": [0.35, 0.25, 0.22, 0.16, 0.02, 0.0],
                    "DPD 60-89": [0.15, 0.12, 0.18, 0.25, 0.28, 0.02],
                    "DPD 90+": [0.05, 0.04, 0.06, 0.10, 0.45, 0.30],
                    "Charge-Off": [0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                },
                "Near-Prime": {
                    "Current": [0.940, 0.050, 0.010, 0.0, 0.0, 0.0],
                    "DPD 1-29": [0.52, 0.28, 0.17, 0.03, 0.0, 0.0],
                    "DPD 30-59": [0.22, 0.18, 0.28, 0.28, 0.04, 0.0],
                    "DPD 60-89": [0.10, 0.08, 0.12, 0.28, 0.38, 0.04],
                    "DPD 90+": [0.03, 0.02, 0.04, 0.06, 0.43, 0.42],
                    "Charge-Off": [0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                },
                "Subprime": {
                    "Current": [0.875, 0.095, 0.030, 0.0, 0.0, 0.0],
                    "DPD 1-29": [0.34, 0.30, 0.29, 0.07, 0.0, 0.0],
                    "DPD 30-59": [0.14, 0.14, 0.26, 0.38, 0.08, 0.0],
                    "DPD 60-89": [0.06, 0.05, 0.09, 0.24, 0.48, 0.08],
                    "DPD 90+": [0.02, 0.01, 0.02, 0.05, 0.34, 0.56],
                    "Charge-Off": [0.0, 0.0, 0.0, 0.0, 0.0, 1.0],
                },
            }

            bucket_dpd_map = {
                "Current": 0,
                "DPD 1-29": 15,
                "DPD 30-59": 45,
                "DPD 60-89": 75,
                "DPD 90+": 105,
                "Charge-Off": 135,
            }

            loan_counter = 1
            for v_idx, vintage in enumerate(VINTAGE_MONTHS):
                # Subprime share increases slightly in later 2025 vintages
                subprime_p = 0.26 + (0.04 if v_idx >= 5 else 0.0)
                prime_p = 0.42 - (0.03 if v_idx >= 5 else 0.0)
                near_p = 1.0 - prime_p - subprime_p

                for _ in range(150):
                    tier = str(rng.choice(["Prime", "Near-Prime", "Subprime"], p=[prime_p, near_p, subprime_p]))
                    if tier == "Prime":
                        score = int(rng.integers(700, 830))
                        prod_id = str(rng.choice(["PROD-01", "PROD-04"], p=[0.75, 0.25]))
                        apr = round(float(rng.uniform(10.5, 13.5)), 2)
                        principal = round(float(rng.uniform(12000, 35000)), 2)
                        income = round(float(rng.uniform(85000, 195000)), 2)
                    elif tier == "Near-Prime":
                        score = int(rng.integers(620, 700))
                        prod_id = str(rng.choice(["PROD-02", "PROD-04"], p=[0.75, 0.25]))
                        apr = round(float(rng.uniform(16.0, 20.5)), 2)
                        principal = round(float(rng.uniform(7000, 22000)), 2)
                        income = round(float(rng.uniform(52000, 110000)), 2)
                    else:
                        score = int(rng.integers(520, 620))
                        prod_id = "PROD-03"
                        apr = round(float(rng.uniform(24.0, 29.5)), 2)
                        principal = round(float(rng.uniform(3500, 12000)), 2)
                        income = round(float(rng.uniform(30000, 68000)), 2)

                    b_id = f"BRW-{loan_counter:04d}"
                    l_id = f"LN-{loan_counter:04d}"
                    region = str(rng.choice(regions, p=[0.40, 0.25, 0.25, 0.10]))
                    emp_years = int(rng.integers(1, 20))

                    borrower_rows.append((b_id, score, tier, income, region, emp_years))
                    orig_rows.append((l_id, b_id, prod_id, vintage, principal, apr, score, tier))

                    # Simulate MOB 0..12
                    term = 24 if prod_id in ("PROD-03", "PROD-04") else 36
                    monthly_rate = (apr / 100.0) / 12.0
                    sched_pmt = round(
                        principal * (monthly_rate * (1 + monthly_rate) ** term)
                        / ((1 + monthly_rate) ** term - 1),
                        2,
                    )

                    bucket = "Current"
                    outstanding = principal
                    charged_off_already = False

                    for mob in range(0, 13):
                        r_month = _add_months(vintage, mob)
                        if mob > 0:
                            probs = list(base_transitions[tier][bucket])
                            # Extra stress on 2025-09..2025-11 Subprime cohorts
                            if tier == "Subprime" and v_idx >= 5 and bucket == "Current":
                                probs = [0.835, 0.115, 0.050, 0.0, 0.0, 0.0]
                            bucket = str(rng.choice(BUCKETS, p=probs))

                        dpd_days = bucket_dpd_map[bucket]
                        if charged_off_already:
                            interest_earned = 0.0
                            actual_pmt = 0.0
                            charge_off_amt = 0.0
                        elif bucket == "Charge-Off":
                            charged_off_already = True
                            interest_earned = 0.0
                            actual_pmt = 0.0
                            charge_off_amt = round(outstanding, 2)
                            outstanding = 0.0
                        else:
                            interest_earned = round(outstanding * monthly_rate, 2)
                            if bucket == "Current":
                                actual_pmt = sched_pmt
                            elif bucket == "DPD 1-29":
                                actual_pmt = round(sched_pmt * 0.65, 2)
                            else:
                                actual_pmt = 0.0
                                interest_earned = round(interest_earned * 0.25, 2)
                            principal_paid = max(0.0, actual_pmt - interest_earned)
                            outstanding = round(max(0.0, outstanding - principal_paid), 2)
                            charge_off_amt = 0.0

                        repay_rows.append(
                            (
                                l_id,
                                r_month,
                                mob,
                                bucket,
                                dpd_days,
                                sched_pmt,
                                actual_pmt,
                                interest_earned,
                                outstanding,
                                charge_off_amt,
                            )
                        )

                    loan_counter += 1

            cur.executemany(
                "INSERT INTO dim_borrowers VALUES (?, ?, ?, ?, ?, ?)",
                borrower_rows,
            )
            cur.executemany(
                "INSERT INTO fct_loan_originations VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                orig_rows,
            )
            cur.executemany(
                """
                INSERT INTO fct_monthly_repayments (
                    loan_id, repayment_month, mob, dpd_bucket, dpd_days,
                    scheduled_payment, actual_payment, interest_earned,
                    principal_outstanding, charge_off_amount
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                repay_rows,
            )

        conn.commit()
    finally:
        conn.close()
    return db_path
