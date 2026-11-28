"""Automated Excel Vintage Workbook (openpyxl) & Power BI Star-Schema ZIP Bundle exporter."""

from __future__ import annotations

import io
import sqlite3
import zipfile
from pathlib import Path
from typing import Dict

import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
import pandas as pd

from src.warehouse import DEFAULT_DB_PATH, ensure_lending_warehouse_seeded

DAX_MEASURES_TEXT = """// Power BI DAX Measures Reference — Fintech Lending Risk Studio
Total Origination Principal = SUM(fct_loan_originations[principal_amount])
Total Interest Earned = SUM(fct_monthly_repayments[interest_earned])
Total Charge-Off Losses = SUM(fct_monthly_repayments[charge_off_amount])
Gross Interest Yield % = DIVIDE([Total Interest Earned], [Total Origination Principal], 0)
Credit Loss Rate % = DIVIDE([Total Charge-Off Losses], [Total Origination Principal], 0)
DPD 30+ Balance = CALCULATE(SUM(fct_monthly_repayments[principal_outstanding]), fct_monthly_repayments[dpd_days] >= 30)
DPD 90+ Balance = CALCULATE(SUM(fct_monthly_repayments[principal_outstanding]), fct_monthly_repayments[dpd_days] >= 90)
"""


def _write_styled_sheet(ws: openpyxl.worksheet.worksheet.Worksheet, df: pd.DataFrame) -> None:
    header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
    header_font = Font(color="F8FAFC", bold=True)

    headers = [str(c) for c in df.columns]
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center")

    for row in df.itertuples(index=False, name=None):
        ws.append(list(row))

    for col_idx, col_name in enumerate(headers, start=1):
        max_len = max([len(col_name)] + [len(str(v)) for v in df.iloc[:, col_idx - 1].head(50)])
        ws.column_dimensions[get_column_letter(col_idx)].width = min(38, max(12, max_len + 4))


def build_vintage_excel_workbook(
    vintage_df: pd.DataFrame,
    roll_matrix: pd.DataFrame,
    baseline_policy: Dict[str, float],
    tightened_policy: Dict[str, float],
    tier_df: pd.DataFrame,
) -> bytes:
    """Build a 5-tab formatted openpyxl Excel Vintage & Risk Workbook in memory."""
    wb = openpyxl.Workbook()

    ws_exec = wb.active
    ws_exec.title = "Executive_Summary"
    exec_df = pd.DataFrame(
        [
            {"Metric": "Approved Loans", "Baseline": baseline_policy["approved_loans"], "Tightened": tightened_policy["approved_loans"]},
            {"Metric": "Origination Volume ($)", "Baseline": baseline_policy["origination_volume"], "Tightened": tightened_policy["origination_volume"]},
            {"Metric": "Gross Interest Yield (%)", "Baseline": baseline_policy["gross_interest_yield_pct"], "Tightened": tightened_policy["gross_interest_yield_pct"]},
            {"Metric": "Cost of Funds (%)", "Baseline": baseline_policy["cost_of_funds_pct"], "Tightened": tightened_policy["cost_of_funds_pct"]},
            {"Metric": "Credit Loss Rate (%)", "Baseline": baseline_policy["credit_loss_rate_pct"], "Tightened": tightened_policy["credit_loss_rate_pct"]},
            {"Metric": "Risk-Adjusted NIM (%)", "Baseline": baseline_policy["risk_adjusted_nim_pct"], "Tightened": tightened_policy["risk_adjusted_nim_pct"]},
            {"Metric": "Net Profit After Losses ($)", "Baseline": baseline_policy["net_profit_after_losses"], "Tightened": tightened_policy["net_profit_after_losses"]},
        ]
    )
    _write_styled_sheet(ws_exec, exec_df)

    dpd30_piv = vintage_df.pivot(index="origination_month", columns="mob", values="cum_dpd_30_pct").reset_index()
    dpd30_piv.columns = [f"MOB_{c}" if isinstance(c, int) else str(c) for c in dpd30_piv.columns]
    ws_v30 = wb.create_sheet("Vintage_DPD30_Heatmap")
    _write_styled_sheet(ws_v30, dpd30_piv)

    dpd90_piv = vintage_df.pivot(index="origination_month", columns="mob", values="cum_dpd_90_pct").reset_index()
    dpd90_piv.columns = [f"MOB_{c}" if isinstance(c, int) else str(c) for c in dpd90_piv.columns]
    ws_v90 = wb.create_sheet("Vintage_DPD90_Heatmap")
    _write_styled_sheet(ws_v90, dpd90_piv)

    roll_reset = roll_matrix.reset_index().rename(columns={"from_bucket": "From \\ To (%)"})
    ws_roll = wb.create_sheet("Roll_Rate_Matrix")
    _write_styled_sheet(ws_roll, roll_reset)

    ws_tier = wb.create_sheet("Policy_Simulation")
    _write_styled_sheet(ws_tier, tier_df)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_lending_powerbi_zip(
    vintage_df: pd.DataFrame,
    roll_long_df: pd.DataFrame,
    db_path: Path = DEFAULT_DB_PATH,
) -> bytes:
    """Export all 4 Star-Schema tables + Vintage/Roll-Rate summaries + DAX Measures as a ZIP bundle."""
    ensure_lending_warehouse_seeded(db_path)
    ro_uri = f"file:{db_path.resolve().as_posix()}?mode=ro"
    conn = sqlite3.connect(ro_uri, uri=True)
    try:
        tables = {
            "dim_borrowers.csv": pd.read_sql_query("SELECT * FROM dim_borrowers", conn),
            "dim_loan_products.csv": pd.read_sql_query("SELECT * FROM dim_loan_products", conn),
            "fct_loan_originations.csv": pd.read_sql_query("SELECT * FROM fct_loan_originations", conn),
            "fct_monthly_repayments.csv": pd.read_sql_query("SELECT * FROM fct_monthly_repayments", conn),
        }
    finally:
        conn.close()

    tables["Vintage_Curves.csv"] = vintage_df
    tables["Roll_Rate_Transitions.csv"] = roll_long_df

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname, df in tables.items():
            zf.writestr(fname, df.to_csv(index=False))
        zf.writestr("DAX_Measures_Reference.txt", DAX_MEASURES_TEXT)
    buf.seek(0)
    return buf.getvalue()
