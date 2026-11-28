"""Fintech Lending Risk & Credit Policy Studio — Streamlit Application (Port 8518)."""

from __future__ import annotations

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from src.analytics import (
    fetch_roll_rate_matrix,
    fetch_vintage_curves,
    simulate_credit_policy,
)
from src.exporter import build_lending_powerbi_zip, build_vintage_excel_workbook
from src.warehouse import DEFAULT_DB_PATH, ensure_lending_warehouse_seeded

st.set_page_config(
    page_title="Fintech Lending Risk & Credit Policy Studio",
    page_icon="🏦",
    layout="wide",
    initial_sidebar_state="expanded",
)


def _fmt_currency(val: float) -> str:
    abs_v = abs(val)
    sign = "-" if val < 0 else ""
    if abs_v >= 1_000_000:
        return f"{sign}${abs_v / 1_000_000:,.2f}M"
    if abs_v >= 1_000:
        return f"{sign}${abs_v / 1_000:,.1f}K"
    return f"{sign}${abs_v:,.0f}"


def main() -> None:
    ensure_lending_warehouse_seeded(DEFAULT_DB_PATH)

    vintage_df, vintage_sql = fetch_vintage_curves(DEFAULT_DB_PATH)
    roll_matrix, roll_long_df, roll_sql = fetch_roll_rate_matrix(DEFAULT_DB_PATH)

    with st.sidebar:
        st.title("🏦 Credit Risk Controls")
        st.caption(f"Warehouse: `{DEFAULT_DB_PATH.name}` (1,200 Loans · MOB 0–12)")

        st.subheader("1. Credit Policy Simulator")
        min_score = st.slider(
            "Minimum Credit Score Cutoff",
            min_value=520,
            max_value=700,
            value=600,
            step=10,
        )
        subprime_cap = st.slider(
            "Subprime Approval Cap (%)",
            min_value=0,
            max_value=100,
            value=35,
            step=5,
        )
        cost_of_funds = st.slider(
            "Cost of Funds (%)",
            min_value=3.5,
            max_value=7.5,
            value=5.0,
            step=0.25,
        )

        baseline_pol, tightened_pol, tier_df = simulate_credit_policy(
            db_path=DEFAULT_DB_PATH,
            min_score_cutoff=min_score,
            subprime_approval_cap_pct=subprime_cap,
            cost_of_funds_pct=cost_of_funds,
        )

        st.divider()
        st.subheader("2. Automated BI Exports")
        excel_bytes = build_vintage_excel_workbook(
            vintage_df, roll_matrix, baseline_pol, tightened_pol, tier_df
        )
        pbi_zip_bytes = build_lending_powerbi_zip(vintage_df, roll_long_df, DEFAULT_DB_PATH)

        st.download_button(
            label="📥 Export Excel Vintage Workbook (.xlsx)",
            data=excel_bytes,
            file_name="Fintech_Vintage_Risk_Workbook.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
        st.download_button(
            label="📊 Export Power BI Star-Schema (.zip)",
            data=pbi_zip_bytes,
            file_name="Lending_Risk_PowerBI_Star_Schema.zip",
            mime="application/zip",
            use_container_width=True,
        )

    st.title("Fintech Lending Risk & Credit Policy Studio")
    st.caption(
        "Relational SQLite Warehouse (`dim_borrowers`, `dim_loan_products`, `fct_loan_originations`, `fct_monthly_repayments`) | Port 8518"
    )

    nim_delta = tightened_pol["risk_adjusted_nim_pct"] - baseline_pol["risk_adjusted_nim_pct"]
    loss_delta = tightened_pol["credit_loss_rate_pct"] - baseline_pol["credit_loss_rate_pct"]
    mob12 = vintage_df[vintage_df["mob"] == 12]
    avg_mob12_dpd30 = float(mob12["cum_dpd_30_pct"].mean()) if not mob12.empty else 0.0
    avg_mob12_dpd90 = float(mob12["cum_dpd_90_pct"].mean()) if not mob12.empty else 0.0

    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "Baseline Origination Vol",
        _fmt_currency(baseline_pol["origination_volume"]),
        delta=f"{baseline_pol['approved_loans']:,} loans",
        delta_color="off",
    )
    c2.metric("MOB 12 Avg DPD 30+", f"{avg_mob12_dpd30:.2f}%")
    c3.metric("MOB 12 Avg DPD 90+", f"{avg_mob12_dpd90:.2f}%")
    c4.metric(
        "Simulated Credit Loss %",
        f"{tightened_pol['credit_loss_rate_pct']:.2f}%",
        delta=f"{loss_delta:+.2f} pp vs Baseline",
        delta_color="inverse",
    )
    c5.metric(
        "Risk-Adjusted NIM %",
        f"{tightened_pol['risk_adjusted_nim_pct']:.2f}%",
        delta=f"{nim_delta:+.2f} pp vs Baseline",
    )

    tab_vintage, tab_roll, tab_policy = st.tabs(
        [
            "📈 Origination Vintage Heatmap & Curve",
            "🔄 Delinquency Roll-Rate Matrix",
            "⚖️ Credit Policy & Risk-Adjusted Yield",
        ]
    )

    with tab_vintage:
        st.subheader("Origination Vintage Delinquency Analysis (MOB 0–12)")
        metric_choice = st.radio(
            "Select Delinquency Metric",
            options=["Cumulative DPD 30+ (%)", "Cumulative DPD 90+ (%)"],
            horizontal=True,
        )
        val_col = "cum_dpd_30_pct" if "30+" in metric_choice else "cum_dpd_90_pct"

        piv = vintage_df.pivot(index="origination_month", columns="mob", values=val_col)
        col_hm, col_curve = st.columns(2)
        with col_hm:
            fig_hm = px.imshow(
                piv,
                text_auto=".1f",
                color_continuous_scale="YlOrRd",
                title=f"Vintage Heatmap — {metric_choice}",
                labels=dict(x="Months on Book (MOB)", y="Origination Vintage", color="%"),
            )
            fig_hm.update_layout(
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                height=400,
                margin=dict(l=20, r=20, t=50, b=20),
            )
            st.plotly_chart(fig_hm, use_container_width=True)

        with col_curve:
            fig_curve = px.line(
                vintage_df,
                x="mob",
                y=val_col,
                color="origination_month",
                markers=True,
                title=f"Vintage Loss Curves Across MOB 0–12 — {metric_choice}",
                labels={
                    "mob": "Months on Book (MOB)",
                    val_col: metric_choice,
                    "origination_month": "Vintage",
                },
            )
            fig_curve.update_layout(
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(15,23,42,0.45)",
                height=400,
                margin=dict(l=20, r=20, t=50, b=20),
            )
            st.plotly_chart(fig_curve, use_container_width=True)

        with st.expander("🔍 Audited SQL Vintage Window Query"):
            st.code(vintage_sql, language="sql")

    with tab_roll:
        st.subheader("Month-over-Month Delinquency Roll-Rate Transition Matrix")
        fig_roll = px.imshow(
            roll_matrix,
            text_auto=".1f",
            color_continuous_scale="Blues",
            title="MoM Bucket Migration Probability (%) — Current to Charge-Off",
            labels=dict(x="Next Month Bucket (t+1)", y="Current Month Bucket (t)", color="Migration %"),
        )
        fig_roll.update_layout(
            template="plotly_dark",
            paper_bgcolor="rgba(0,0,0,0)",
            height=430,
            margin=dict(l=20, r=20, t=50, b=20),
        )
        st.plotly_chart(fig_roll, use_container_width=True)

        st.markdown("**Transition Counts & Probabilities**")
        st.dataframe(roll_long_df, use_container_width=True, hide_index=True)

        with st.expander("🔍 Audited SQL LAG() Transition Query"):
            st.code(roll_sql, language="sql")

    with tab_policy:
        st.subheader(
            f"Credit Policy Simulator (Min Score ≥ {min_score} | Subprime Cap: {subprime_cap}% | CoF: {cost_of_funds:.2f}%)"
        )
        p1, p2, p3, p4 = st.columns(4)
        p1.metric(
            "Tightened Volume",
            _fmt_currency(tightened_pol["origination_volume"]),
            delta=f"{tightened_pol['approved_loans'] - baseline_pol['approved_loans']} loans",
            delta_color="off",
        )
        p2.metric(
            "Gross Interest Yield",
            f"{tightened_pol['gross_interest_yield_pct']:.2f}%",
            delta=f"{tightened_pol['gross_interest_yield_pct'] - baseline_pol['gross_interest_yield_pct']:+.2f} pp",
        )
        p3.metric(
            "Risk-Adjusted NIM %",
            f"{tightened_pol['risk_adjusted_nim_pct']:.2f}%",
            delta=f"{nim_delta:+.2f} pp vs Baseline",
        )
        p4.metric(
            "Net Profit After Losses",
            _fmt_currency(tightened_pol["net_profit_after_losses"]),
            delta=_fmt_currency(
                tightened_pol["net_profit_after_losses"] - baseline_pol["net_profit_after_losses"]
            ),
        )

        col_wf, col_tbl = st.columns([1.05, 1.15])
        with col_wf:
            fig_nim = go.Figure(
                go.Waterfall(
                    orientation="v",
                    measure=["absolute", "relative", "relative", "total"],
                    x=["Gross Yield %", "Cost of Funds %", "Credit Loss Rate %", "Risk-Adjusted NIM %"],
                    y=[
                        tightened_pol["gross_interest_yield_pct"],
                        -tightened_pol["cost_of_funds_pct"],
                        -tightened_pol["credit_loss_rate_pct"],
                        tightened_pol["risk_adjusted_nim_pct"],
                    ],
                    text=[
                        f"{tightened_pol['gross_interest_yield_pct']:.2f}%",
                        f"-{tightened_pol['cost_of_funds_pct']:.2f}%",
                        f"-{tightened_pol['credit_loss_rate_pct']:.2f}%",
                        f"{tightened_pol['risk_adjusted_nim_pct']:.2f}%",
                    ],
                    textposition="outside",
                    increasing={"marker": {"color": "#10B981"}},
                    decreasing={"marker": {"color": "#EF4444"}},
                    totals={"marker": {"color": "#38BDF8"}},
                )
            )
            fig_nim.update_layout(
                title="Tightened Policy: Risk-Adjusted NIM Bridge (%)",
                template="plotly_dark",
                paper_bgcolor="rgba(0,0,0,0)",
                plot_bgcolor="rgba(15,23,42,0.45)",
                yaxis_title="Annualized %",
                height=390,
                margin=dict(l=20, r=20, t=50, b=20),
                showlegend=False,
            )
            st.plotly_chart(fig_nim, use_container_width=True)

        with col_tbl:
            st.markdown("**Credit Tier Impact: Baseline vs. Tightened Policy**")
            st.dataframe(tier_df, use_container_width=True, hide_index=True)


if __name__ == "__main__":
    main()
