# Fintech Lending Risk & Credit Policy Studio

An interactive **SQLite Star-Schema + Python + Plotly + openpyxl + Streamlit** consumer & SMB lending risk platform (Port `8518`) tracking origination vintages, delinquency roll rates, and risk-adjusted Net Interest Margin (NIM).

---

## Business Problem
Fintech lenders expanding into Near-Prime and Subprime segments often see headline origination growth mask rising **MOB 6–12 charge-offs**—making it critical to monitor cohort vintage curves, month-over-month delinquency roll rates, and the exact trade-off between approval volume and **Risk-Adjusted NIM after Losses**.

## Architecture
- **Relational SQLite Warehouse (`src/warehouse.py` → `data/lending_risk.db`)**:
  - `dim_borrowers` (1,200 borrowers across `Prime`, `Near-Prime`, `Subprime`)
  - `dim_loan_products` (4 loan products with APR, fee, and cost-of-funds assumptions)
  - `fct_loan_originations` (8 monthly origination vintages `2025-04`–`2025-11`)
  - `fct_monthly_repayments` (15,600 monthly loan snapshots across `MOB 0–12`)
- **3 Analytical Modules (`src/analytics.py`)**:
  1. **Origination Vintage Heatmap & Curve**: SQL running `MAX() OVER (...)` window functions tracking Cumulative DPD 30+ and DPD 90+ across `MOB 0–12`.
  2. **Delinquency Roll-Rate Transition Matrix**: SQL `LAG() OVER (PARTITION BY loan_id ORDER BY mob)` computing MoM bucket migration from `Current` to `Charge-Off`.
  3. **Credit Policy & Risk-Adjusted Yield Simulator**: Models Subprime credit score cutoffs and approval caps to quantify impact on Gross Yield, Credit Loss Rate, and **Risk-Adjusted NIM after Losses**.
- **Automated BI Exporter (`src/exporter.py`)**:
  - 5-tab formatted `openpyxl` Vintage Workbook (`Fintech_Vintage_Risk_Workbook.xlsx`)
  - Power BI Star-Schema ZIP Bundle (`dim_borrowers.csv`, `dim_loan_products.csv`, `fct_loan_originations.csv`, `fct_monthly_repayments.csv`, `Vintage_Curves.csv`, `Roll_Rate_Transitions.csv`, `DAX_Measures_Reference.txt`)

## Setup & Run
```bash
pip install -r requirements.txt
python -m unittest discover -s tests -v
streamlit run app.py --server.port 8518
```
