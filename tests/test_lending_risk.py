"""Unit & integration tests for Fintech Lending Risk & Credit Policy Studio."""

from __future__ import annotations

import io
import sqlite3
import sys
import unittest
import zipfile
from pathlib import Path

import openpyxl

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.analytics import (  # noqa: E402
    fetch_roll_rate_matrix,
    fetch_vintage_curves,
    simulate_credit_policy,
)
from src.exporter import build_lending_powerbi_zip, build_vintage_excel_workbook  # noqa: E402
from src.warehouse import BUCKETS, DEFAULT_DB_PATH, ensure_lending_warehouse_seeded  # noqa: E402


class TestFintechLendingRiskStudio(unittest.TestCase):
    def test_warehouse_star_schema_seeded(self) -> None:
        db_path = ensure_lending_warehouse_seeded(DEFAULT_DB_PATH)
        conn = sqlite3.connect(str(db_path))
        try:
            tables = {
                r[0]
                for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            self.assertTrue(
                {
                    "dim_borrowers",
                    "dim_loan_products",
                    "fct_loan_originations",
                    "fct_monthly_repayments",
                }.issubset(tables)
            )
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fct_loan_originations").fetchone()[0], 1200)
            self.assertEqual(conn.execute("SELECT COUNT(*) FROM fct_monthly_repayments").fetchone()[0], 15600)
        finally:
            conn.close()

    def test_vintage_curves_sql_monotonic_across_mob(self) -> None:
        df, sql = fetch_vintage_curves(DEFAULT_DB_PATH)
        self.assertIn("OVER (", sql)
        self.assertEqual(set(df["mob"]), set(range(0, 13)))
        # Cumulative DPD 30+ must be non-decreasing across MOB for every vintage
        for _, grp in df.groupby("origination_month"):
            vals = grp.sort_values("mob")["cum_dpd_30_pct"].tolist()
            self.assertEqual(vals, sorted(vals))

    def test_roll_rate_matrix_rows_sum_to_100(self) -> None:
        matrix, long_df, sql = fetch_roll_rate_matrix(DEFAULT_DB_PATH)
        self.assertIn("LAG(", sql)
        self.assertEqual(list(matrix.index), BUCKETS)
        self.assertEqual(list(matrix.columns), BUCKETS)
        for bucket in BUCKETS:
            row_sum = float(matrix.loc[bucket].sum())
            self.assertAlmostEqual(row_sum, 100.0, places=0)
        self.assertFalse(long_df.empty)

    def test_credit_policy_tightening_reduces_losses(self) -> None:
        base, tight, tier_df = simulate_credit_policy(
            DEFAULT_DB_PATH,
            min_score_cutoff=620,
            subprime_approval_cap_pct=0,
            cost_of_funds_pct=5.0,
        )
        self.assertLess(tight["approved_loans"], base["approved_loans"])
        self.assertLess(tight["credit_loss_rate_pct"], base["credit_loss_rate_pct"])
        self.assertEqual(len(tier_df), 3)

    def test_excel_and_powerbi_exports(self) -> None:
        vintage_df, _ = fetch_vintage_curves(DEFAULT_DB_PATH)
        roll_matrix, roll_long_df, _ = fetch_roll_rate_matrix(DEFAULT_DB_PATH)
        base, tight, tier_df = simulate_credit_policy(DEFAULT_DB_PATH)

        xlsx_bytes = build_vintage_excel_workbook(vintage_df, roll_matrix, base, tight, tier_df)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes))
        self.assertEqual(
            wb.sheetnames,
            [
                "Executive_Summary",
                "Vintage_DPD30_Heatmap",
                "Vintage_DPD90_Heatmap",
                "Roll_Rate_Matrix",
                "Policy_Simulation",
            ],
        )

        zip_bytes = build_lending_powerbi_zip(vintage_df, roll_long_df, DEFAULT_DB_PATH)
        with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
            self.assertEqual(
                set(zf.namelist()),
                {
                    "dim_borrowers.csv",
                    "dim_loan_products.csv",
                    "fct_loan_originations.csv",
                    "fct_monthly_repayments.csv",
                    "Vintage_Curves.csv",
                    "Roll_Rate_Transitions.csv",
                    "DAX_Measures_Reference.txt",
                },
            )


if __name__ == "__main__":
    unittest.main()
