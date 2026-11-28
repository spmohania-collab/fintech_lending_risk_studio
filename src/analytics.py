"""SQL & risk analytics engine for Vintage Curves, Roll-Rate Matrix, and Credit Policy Yield Simulator."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Dict, Tuple

import pandas as pd

from src.warehouse import BUCKETS, DEFAULT_DB_PATH, ensure_lending_warehouse_seeded


def fetch_vintage_curves(db_path: Path = DEFAULT_DB_PATH) -> Tuple[pd.DataFrame, str]:
    """
    Compute cumulative DPD 30+ and DPD 90+ rates across MOB 0-12 by origination vintage in SQL
    using running MAX() window functions per loan.
    """
    ensure_lending_warehouse_seeded(db_path)
    sql = """
    WITH loan_mob_flags AS (
        SELECT
            o.origination_month,
            o.loan_id,
            o.principal_amount,
            r.mob,
            MAX(CASE WHEN r.dpd_days >= 30 THEN 1 ELSE 0 END) OVER (
                PARTITION BY o.loan_id
                ORDER BY r.mob
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) AS ever_dpd_30_flag,
            MAX(CASE WHEN r.dpd_days >= 90 THEN 1 ELSE 0 END) OVER (
                PARTITION BY o.loan_id
                ORDER BY r.mob
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) AS ever_dpd_90_flag,
            MAX(CASE WHEN r.dpd_bucket = 'Charge-Off' THEN 1 ELSE 0 END) OVER (
                PARTITION BY o.loan_id
                ORDER BY r.mob
                ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW
            ) AS ever_co_flag
        FROM fct_loan_originations o
        INNER JOIN fct_monthly_repayments r ON o.loan_id = r.loan_id
    )
    SELECT
        origination_month,
        mob,
        COUNT(*) AS active_loans,
        ROUND(SUM(principal_amount), 2) AS cohort_principal,
        ROUND(SUM(ever_dpd_30_flag * principal_amount) * 100.0 / NULLIF(SUM(principal_amount), 0), 2) AS cum_dpd_30_pct,
        ROUND(SUM(ever_dpd_90_flag * principal_amount) * 100.0 / NULLIF(SUM(principal_amount), 0), 2) AS cum_dpd_90_pct,
        ROUND(SUM(ever_co_flag * principal_amount) * 100.0 / NULLIF(SUM(principal_amount), 0), 2) AS cum_charge_off_pct
    FROM loan_mob_flags
    GROUP BY origination_month, mob
    ORDER BY origination_month ASC, mob ASC
    """
    ro_uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(ro_uri, uri=True)
    try:
        df = pd.read_sql_query(sql, conn)
    finally:
        conn.close()
    return df, sql


def fetch_roll_rate_matrix(db_path: Path = DEFAULT_DB_PATH) -> Tuple[pd.DataFrame, pd.DataFrame, str]:
    """
    Compute month-over-month delinquency bucket transition matrix (Current -> Charge-Off)
    using SQL LAG() window function on fct_monthly_repayments.
    Returns (transition_pct_matrix, long_transitions_df, sql).
    """
    ensure_lending_warehouse_seeded(db_path)
    sql = """
    WITH transitions AS (
        SELECT
            loan_id,
            mob,
            LAG(dpd_bucket) OVER (PARTITION BY loan_id ORDER BY mob) AS from_bucket,
            dpd_bucket AS to_bucket
        FROM fct_monthly_repayments
    ),
    counts AS (
        SELECT
            from_bucket,
            to_bucket,
            COUNT(*) AS transition_count
        FROM transitions
        WHERE from_bucket IS NOT NULL
        GROUP BY from_bucket, to_bucket
    )
    SELECT
        from_bucket,
        to_bucket,
        transition_count,
        ROUND(
            transition_count * 100.0 / NULLIF(SUM(transition_count) OVER (PARTITION BY from_bucket), 0),
            2
        ) AS transition_pct
    FROM counts
    ORDER BY from_bucket, to_bucket
    """
    ro_uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(ro_uri, uri=True)
    try:
        long_df = pd.read_sql_query(sql, conn)
    finally:
        conn.close()

    matrix = (
        long_df.pivot(index="from_bucket", columns="to_bucket", values="transition_pct")
        .reindex(index=BUCKETS, columns=BUCKETS, fill_value=0.0)
        .fillna(0.0)
    )
    return matrix, long_df, sql


def simulate_credit_policy(
    db_path: Path = DEFAULT_DB_PATH,
    min_score_cutoff: int = 600,
    subprime_approval_cap_pct: int = 35,
    cost_of_funds_pct: float = 5.0,
) -> Tuple[Dict[str, float], Dict[str, float], pd.DataFrame]:
    """
    Simulate Baseline (unrestricted) vs. Tightened Credit Policy (Subprime score cutoff & cap)
    and compute Risk-Adjusted Net Interest Margin (NIM) after Credit Losses.
    """
    ensure_lending_warehouse_seeded(db_path)
    sql = """
    WITH loan_perf AS (
        SELECT
            o.loan_id,
            o.credit_score,
            o.credit_tier,
            o.principal_amount,
            o.apr,
            SUM(r.interest_earned) AS total_interest_earned,
            SUM(r.charge_off_amount) AS total_charge_off
        FROM fct_loan_originations o
        INNER JOIN fct_monthly_repayments r ON o.loan_id = r.loan_id
        GROUP BY o.loan_id, o.credit_score, o.credit_tier, o.principal_amount, o.apr
    )
    SELECT * FROM loan_perf ORDER BY loan_id ASC
    """
    ro_uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(ro_uri, uri=True)
    try:
        loans_df = pd.read_sql_query(sql, conn)
    finally:
        conn.close()

    def _summarize(df: pd.DataFrame) -> Dict[str, float]:
        if df.empty:
            return {
                "approved_loans": 0,
                "origination_volume": 0.0,
                "gross_interest_yield_pct": 0.0,
                "cost_of_funds_pct": cost_of_funds_pct,
                "credit_loss_rate_pct": 0.0,
                "risk_adjusted_nim_pct": 0.0,
                "net_profit_after_losses": 0.0,
            }
        vol = float(df["principal_amount"].sum())
        interest = float(df["total_interest_earned"].sum())
        losses = float(df["total_charge_off"].sum())
        # Annualized over 12-month MOB horizon
        gross_yield = (interest / vol) * 100.0
        loss_rate = (losses / vol) * 100.0
        cof_dollars = vol * (cost_of_funds_pct / 100.0)
        net_profit = interest - cof_dollars - losses
        nim_after_losses = gross_yield - cost_of_funds_pct - loss_rate
        return {
            "approved_loans": int(len(df)),
            "origination_volume": round(vol, 2),
            "gross_interest_yield_pct": round(gross_yield, 2),
            "cost_of_funds_pct": round(cost_of_funds_pct, 2),
            "credit_loss_rate_pct": round(loss_rate, 2),
            "risk_adjusted_nim_pct": round(nim_after_losses, 2),
            "net_profit_after_losses": round(net_profit, 2),
        }

    baseline_summary = _summarize(loans_df)

    # Apply tightened policy: score >= min_score_cutoff AND cap remaining Subprime loans deterministically
    eligible = loans_df[loans_df["credit_score"] >= min_score_cutoff].copy()
    subprime_elig = eligible[eligible["credit_tier"] == "Subprime"]
    non_subprime = eligible[eligible["credit_tier"] != "Subprime"]

    keep_n = int(round(len(subprime_elig) * (subprime_approval_cap_pct / 100.0)))
    # Keep highest credit score Subprime borrowers up to cap
    kept_subprime = subprime_elig.sort_values("credit_score", ascending=False).head(keep_n)
    tightened_df = pd.concat([non_subprime, kept_subprime], ignore_index=True)

    tightened_summary = _summarize(tightened_df)

    # Tier breakdown comparison
    tier_rows = []
    for tier in ("Prime", "Near-Prime", "Subprime"):
        b_t = _summarize(loans_df[loans_df["credit_tier"] == tier])
        s_t = _summarize(tightened_df[tightened_df["credit_tier"] == tier])
        tier_rows.append(
            {
                "Credit Tier": tier,
                "Baseline Loans": b_t["approved_loans"],
                "Simulated Loans": s_t["approved_loans"],
                "Baseline Loss %": b_t["credit_loss_rate_pct"],
                "Simulated Loss %": s_t["credit_loss_rate_pct"],
                "Baseline NIM %": b_t["risk_adjusted_nim_pct"],
                "Simulated NIM %": s_t["risk_adjusted_nim_pct"],
            }
        )

    return baseline_summary, tightened_summary, pd.DataFrame(tier_rows)
