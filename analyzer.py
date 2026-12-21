import io
import pandas as pd
import numpy as np


def safe_read_sheet(excel_file, sheet_name, **kwargs):
    try:
        return pd.read_excel(excel_file, sheet_name=sheet_name, **kwargs)
    except Exception:
        return None


def analyze_jic1_workbook(uploaded_file):
    results = {
        "water_balance": {},
        "outliers": pd.DataFrame(),
        "top_clients": pd.DataFrame(),
        "zero_meters": pd.DataFrame(),
        "sudden_zeros": pd.DataFrame(),
        "consumption_drops": pd.DataFrame(),
        "flow_daily": pd.DataFrame(),
        "warnings": [],
    }

    # 1. قراءة ميزان المياه من ورقة Loss Calculation
    loss_df = safe_read_sheet(uploaded_file, "Loss Calculation")
    if loss_df is not None:
        loss_df.columns = [str(c).strip() for c in loss_df.columns]
        label_col = loss_df.columns[0]
        qty_col = next((c for c in loss_df.columns if "Quantity" in c or "m³" in c), loss_df.columns[2])
        cost_col = next((c for c in loss_df.columns if "Cost" in c), None)

        def get_val(keyword, col=qty_col):
            match = loss_df[loss_df[label_col].astype(str).str.contains(keyword, case=False, na=False)]
            if not match.empty:
                val = pd.to_numeric(match.iloc[0][col], errors="coerce")
                return float(val) if pd.notna(val) else 0.0
            return 0.0

        kindasa = get_val("KINDASA INFLOW")
        nwc = get_val("NWC INFLOW")
        total_inflow = get_val("Total Water Inflow") or (kindasa + nwc)
        total_pumped = get_val("Total Pumped Water")
        customer_cons = get_val("Total Consumption")
        building_fm = get_val("Building Flowmeter")
        dist_loss = get_val("Dsitribution Loss|Distribution Loss")
        loss_cost = get_val("Dsitribution Loss|Distribution Loss", cost_col) if cost_col else 0.0

        nrw_pct = (dist_loss / total_pumped * 100) if total_pumped > 0 else 0.0

        results["water_balance"] = {
            "Kindasa Inflow (m³)": round(kindasa, 2),
            "NWC Inflow (m³)": round(nwc, 2),
            "Total Inflow (m³)": round(total_inflow, 2),
            "Total Pumped Water (m³)": round(total_pumped, 2),
            "Customer Consumption (m³)": round(customer_cons, 2),
            "Building Flowmeter (m³)": round(building_fm, 2),
            "Distribution / Unknown Loss (m³)": round(dist_loss, 2),
            "NRW Percentage (%)": round(nrw_pct, 2),
            "Estimated Loss Cost (SAR)": round(loss_cost, 2),
        }
    else:
        results["warnings"].append("لم يتم العثور على ورقة 'Loss Calculation'.")

    # 2. كشف القيم الشاذة في التدفق اليومي من ورقة Flowmeter Inflows
    flow_df = safe_read_sheet(uploaded_file, "Flowmeter Inflows")
    if flow_df is not None and "DATE" in flow_df.columns:
        flow_df["DATE"] = pd.to_datetime(flow_df["DATE"], errors="coerce")
        flow_df = flow_df.dropna(subset=["DATE"]).copy()

        numeric_cols = [c for c in flow_df.columns if c != "DATE"]
        outlier_rows = []
        for col in numeric_cols:
            s = pd.to_numeric(flow_df[col], errors="coerce")
            flow_df[col] = s
            valid = s.dropna()
            if len(valid) >= 5:
                median = valid.median()
                if median > 100:
                    mask = s > (median * 10)
                    for idx in flow_df[mask].index:
                        outlier_rows.append({
                            "Date": flow_df.loc[idx, "DATE"].strftime("%Y-%m-%d"),
                            "Column": col,
                            "Recorded Value (m³)": round(float(flow_df.loc[idx, col]), 2),
                            "Normal Median (m³)": round(float(median), 2),
                            "Likely Cause": "خطأ إدخال بيانات (Data Entry Outlier)",
                        })

        results["outliers"] = pd.DataFrame(outlier_rows)
        results["flow_daily"] = flow_df
    else:
        results["warnings"].append("لم يتم العثور على ورقة 'Flowmeter Inflows' أو عمود DATE.")

    # 3. تحليل استهلاك العملاء والعدادات الصفرية من ورقة Analysis
    analysis_df = safe_read_sheet(uploaded_file, "Analysis")
    if analysis_df is not None and len(analysis_df.columns) >= 4:
        sub = analysis_df.iloc[:, :4].copy()
        sub.columns = ["Land No", "Customer Name", "Zone", "Total Consumption (m³)"]
        sub["Total Consumption (m³)"] = pd.to_numeric(sub["Total Consumption (m³)"], errors="coerce")
        sub = sub.dropna(subset=["Land No", "Total Consumption (m³)"])

        top10 = sub.sort_values(by="Total Consumption (m³)", ascending=False).head(10).copy()
        total_cons_all = sub["Total Consumption (m³)"].sum()
        if total_cons_all > 0:
            top10["Share (%)"] = (top10["Total Consumption (m³)"] / total_cons_all * 100).round(2)
        results["top_clients"] = top10

        zeros = sub[sub["Total Consumption (m³)"] == 0].copy()
        results["zero_meters"] = zeros
    else:
        results["warnings"].append("لم يتم العثور على ورقة 'Analysis'.")

    # 4. تحليل التنازل غير المبرر (>30%) والصفر المفاجئ من ورقة MonthConsumptionsAve
    cons_df = safe_read_sheet(uploaded_file, "MonthConsumptionsAve")
    if cons_df is not None and len(cons_df.columns) >= 15:
        id_cols = ["Land No", "Meter Size", "CR Customer Name", "Phase", "Connection No"]
        available_ids = [c for c in id_cols if c in cons_df.columns]
        month_cols = [
            c for c in cons_df.columns[12:]
            if not str(c).startswith("Unnamed") and cons_df[c].apply(lambda x: pd.notna(x)).sum() > 10
        ]

        if len(month_cols) >= 4:
            for c in month_cols:
                cons_df[c] = pd.to_numeric(cons_df[c], errors="coerce")

            latest_col = month_cols[-1]
            prev_3_cols = month_cols[-4:-1]

            cons_df["Prev_3M_Avg"] = cons_df[prev_3_cols].mean(axis=1)
            cons_df["Latest_Consumption"] = cons_df[latest_col].fillna(0)

            cons_df["Drop_Percent"] = np.where(
                cons_df["Prev_3M_Avg"] > 0,
                ((cons_df["Latest_Consumption"] - cons_df["Prev_3M_Avg"]) / cons_df["Prev_3M_Avg"]) * 100,
                0,
            )

            # الشرط 1: صفر مفاجئ بعد استهلاك
            sudden_zero_mask = (cons_df["Prev_3M_Avg"] > 1) & (cons_df["Latest_Consumption"] == 0)
            sudden_zeros = cons_df.loc[
                sudden_zero_mask,
                available_ids + ["Prev_3M_Avg", "Latest_Consumption", "Drop_Percent"],
            ].copy()
            sudden_zeros["Reference_Month"] = latest_col
            sudden_zeros["Diagnosis"] = "صفر مفاجئ بعد استهلاك (احتمال توقف عداد أو إغلاق)"
            results["sudden_zeros"] = sudden_zeros.sort_values(by="Prev_3M_Avg", ascending=False)

            # الشرط 2: انخفاض غير مبرر أكثر من 30%
            drop_mask = (
                (cons_df["Prev_3M_Avg"] > 1)
                & (cons_df["Latest_Consumption"] > 0)
                & (cons_df["Drop_Percent"] <= -30)
            )
            drops = cons_df.loc[
                drop_mask,
                available_ids + ["Prev_3M_Avg", "Latest_Consumption", "Drop_Percent"],
            ].copy()
            drops["Reference_Month"] = latest_col
            drops["Missing_Volume_Est (m³)"] = (drops["Prev_3M_Avg"] - drops["Latest_Consumption"]).round(2)
            drops["Diagnosis"] = "انخفاض حاد > 30% (احتمال تباطؤ عداد أو تسرب داخلي أصلح)"
            results["consumption_drops"] = drops.sort_values(by="Missing_Volume_Est (m³)", ascending=False)
    else:
        results["warnings"].append("لم يتم العثور على ورقة 'MonthConsumptionsAve' لحساب الانخفاض المفاجئ.")

    return results


def export_summary_excel(results, ai_report_text):
    """توليد ملف إكسل نظيف ومختصر جاهز للأرشفة والإرسال للإدارة."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        wb_df = pd.DataFrame(list(results["water_balance"].items()), columns=["Metric", "Value"])
        wb_df.to_excel(writer, sheet_name="1_Water_Balance", index=False)

        if not results["outliers"].empty:
            results["outliers"].to_excel(writer, sheet_name="2_Data_Outliers", index=False)
        else:
            pd.DataFrame([{"Status": "No extreme outliers detected"}]).to_excel(
                writer, sheet_name="2_Data_Outliers", index=False
            )

        if not results["top_clients"].empty:
            results["top_clients"].to_excel(writer, sheet_name="3_Top10_Clients", index=False)
        if not results["zero_meters"].empty:
            results["zero_meters"].to_excel(writer, sheet_name="4_Zero_Meters", index=False)
        if not results["sudden_zeros"].empty:
            results["sudden_zeros"].to_excel(writer, sheet_name="5_Sudden_Zeros", index=False)
        if not results["consumption_drops"].empty:
            results["consumption_drops"].to_excel(writer, sheet_name="6_Drops_Over_30pct", index=False)

        pd.DataFrame([{"AI_Executive_Report": ai_report_text}]).to_excel(
            writer, sheet_name="7_AI_Agent_Report", index=False
        )

    output.seek(0)
    return output
