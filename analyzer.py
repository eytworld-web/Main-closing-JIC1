import io
import re

import numpy as np
import pandas as pd

EXCEL_CELL_LIMIT = 32767


def safe_read_sheet(book, sheet_name, warnings, **kwargs):
    """قراءة ورقة مع تسجيل السبب الحقيقي للفشل بدل إخفائه."""
    if sheet_name not in book.sheet_names:
        warnings.append(f"لم يتم العثور على ورقة '{sheet_name}'.")
        return None
    try:
        df = book.parse(sheet_name, **kwargs)
    except Exception as e:
        warnings.append(f"تعذرت قراءة ورقة '{sheet_name}': {e}")
        return None
    df.columns = [c.strip() if isinstance(c, str) else c for c in df.columns]
    return df


def to_number(series):
    """تحويل لأرقام مع دعم فاصلة الآلاف مثل '1,250'."""
    return pd.to_numeric(
        series.map(lambda v: v.replace(",", "").strip() if isinstance(v, str) else v),
        errors="coerce",
    )


def detect_period_days_from_flowmeter(book, warnings):
    """
    استخراج عدد أيام الفترة الفعلي تلقائياً من آخر يوم فيه قراءات
    في ورقة 'Flowmeter Readings 2' (أو 'Flowmeter Readings' كبديل).
    """
    sheet_name = None
    for candidate in ["Flowmeter Readings 2", "Flowmeter Readings"]:
        if candidate in book.sheet_names:
            sheet_name = candidate
            break

    if sheet_name is None:
        warnings.append("لم يتم العثور على ورقة 'Flowmeter Readings 2' لحساب عدد الأيام تلقائياً.")
        return None, None, None

    df = safe_read_sheet(book, sheet_name, warnings)
    if df is None or "DATE" not in df.columns:
        warnings.append(f"عمود DATE غير موجود في '{sheet_name}'.")
        return None, None, None

    df["DATE"] = pd.to_datetime(df["DATE"], errors="coerce")
    df = df.dropna(subset=["DATE"]).copy()

    # الأعمدة الرقمية (القراءات) باستثناء التاريخ ودرجة الحرارة
    reading_cols = [
        c for c in df.columns
        if c != "DATE" and "TEMP" not in str(c).upper()
    ]
    if not reading_cols:
        return None, None, None

    numeric_readings = df[reading_cols].apply(to_number)
    # الصف يُعد يوماً بقراءة فعلية إذا كان فيه قراءة واحدة على الأقل > 0
    has_reading = numeric_readings.gt(0).any(axis=1)
    active_dates = df.loc[has_reading, "DATE"].sort_values()

    if active_dates.empty:
        warnings.append(f"لا توجد قراءات فعلية في '{sheet_name}'.")
        return None, None, None

    start_date = active_dates.iloc[0]
    end_date = active_dates.iloc[-1]
    # فرق الأيام بين أول يوم قراءة وآخر يوم قراءة
    days_diff = int((end_date - start_date).days)
    # إذا كانت القراءات تشمل يوم البداية كرصيد افتتاحي (مثلاً 31 Oct إلى 21 Nov = 21 يوماً)
    period_days = days_diff if days_diff > 0 else len(active_dates)

    return period_days, start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")


def calculate_ili(annual_real_loss_m3, mains_length_km, connections, avg_pressure_m,
                  private_pipe_length_km=0.0):
    """
    UARL (L/day) = (18*Lm + 0.8*Nc + 25*Lp) * P
    annual_real_loss_m3: الفاقد الحقيقي السنوي فقط (بدون الفاقد الظاهري).
    لو عندك فاقد فترة: annual = period_loss * 365 / period_days
    avg_pressure_m: بالمتر (1 bar ≈ 10.2 m)
    """
    if annual_real_loss_m3 is None or annual_real_loss_m3 < 0:
        return None
    if mains_length_km <= 0 or connections <= 0 or avg_pressure_m <= 0 or private_pipe_length_km < 0:
        return None
    uarl_l_day = (18.0 * mains_length_km + 0.8 * connections
                  + 25.0 * private_pipe_length_km) * avg_pressure_m
    uarl_m3_year = uarl_l_day * 365.0 / 1000.0
    return {
        "UARL (m³/year)": round(uarl_m3_year, 1),
        "UARL (m³/month)": round(uarl_m3_year / 12.0, 1),
        "Estimated Annual Loss (m³/year)": round(annual_real_loss_m3, 1),
        "ILI": round(annual_real_loss_m3 / uarl_m3_year, 2),
    }


def map_station(zone):
    z = re.sub(r"\s+", " ", str(zone)).strip().lower()
    z = re.sub(r"\.0$", "", z)          # 1.0 -> 1
    z = re.sub(r"^zone[ \-_]*", "", z)  # "Zone 4" -> "4"
    compact = z.replace(" ", "")
    if "housing" in compact or compact in {"1", "2", "1/h", "3north", "3n"}:
        return "Station 1 (Location 1: Housing, 1, 2, 3 North)"
    if compact in {"3south", "3s", "4", "5"}:
        return "Station 3 (Location 2: 3 South, 4, 5)"
    return "أخرى / غير مصنّفة"


def analyze_jic1_workbook(uploaded_file, period_days=None, min_age_years=6,
                          current_year=None):
    """
    period_days: قاموس اختياري {اسم عمود الشهر: عدد أيام القراءة}
                 إذا لم يُمرّر، يتم اكتشاف عدد أيام الفترة تلقائياً من 'Flowmeter Readings 2'.
    """
    current_year = current_year or pd.Timestamp.today().year
    results = {
        "water_balance": {},
        "warnings": [],
        "detected_period_days": None,
        "period_start_date": None,
        "period_end_date": None,
    }
    for key in ["outliers", "top_clients", "zero_meters", "sudden_zeros", "consumption_drops",
                "amr_alarms", "aging_meters", "dma_summary", "flow_daily",
                "missing_readings", "negative_consumption"]:
        results[key] = pd.DataFrame()
    warn = results["warnings"]

    try:
        book = pd.ExcelFile(uploaded_file)  # يفتح الملف مرة واحدة فقط
    except Exception as e:
        warn.append(f"تعذر فتح ملف الإكسل: {e}")
        return results

    # 0. اكتشاف عدد أيام الفترة تلقائياً من Flowmeter Readings 2
    det_days, det_start, det_end = detect_period_days_from_flowmeter(book, warn)
    results["detected_period_days"] = det_days
    results["period_start_date"] = det_start
    results["period_end_date"] = det_end
    if det_days:
        warn.append(f"تم حساب عدد أيام الفترة تلقائياً من 'Flowmeter Readings 2': {det_days} يوماً ({det_start} إلى {det_end}).")

    # 1. ميزان المياه
    loss_df = safe_read_sheet(book, "Loss Calculation", warn)
    if loss_df is not None and len(loss_df.columns) >= 2:
        label_col = loss_df.columns[0]
        qty_col = next((c for c in loss_df.columns if "Quantity" in str(c) or "m³" in str(c)), None)
        if qty_col is None and len(loss_df.columns) >= 3:
            qty_col = loss_df.columns[2]
            warn.append(f"عمود الكمية غير معروف بالاسم، استُخدم العمود '{qty_col}'.")
        cost_col = next((c for c in loss_df.columns if "Cost" in str(c)), None)
        labels = loss_df[label_col].astype(str).str.strip()

        def get_val(pattern, col=qty_col):
            if col is None:
                return None
            match = loss_df[labels.str.contains(pattern, case=False, na=False, regex=True)]
            values = to_number(match[col]).dropna()
            if values.empty:
                warn.append(f"القيمة '{pattern}' غير موجودة في العمود '{col}'.")
                return None
            if len(match) > 1:
                warn.append(f"أكثر من صف يطابق '{pattern}'، استُخدم الأول. تأكد منه.")
            return float(values.iloc[0])

        kindasa = get_val("KINDASA INFLOW")
        nwc = get_val("NWC INFLOW")
        total_inflow = get_val("Total Water Inflow")
        if total_inflow is None and kindasa is not None and nwc is not None:
            total_inflow = kindasa + nwc
        pumped = get_val("Total Pumped Water")
        consumption = get_val("Total Consumption")
        building = get_val("Building Flowmeter")
        loss_pattern = "Dsitribution Loss|Distribution Loss"
        dist_loss = get_val(loss_pattern)
        loss_cost = get_val(loss_pattern, cost_col) if cost_col is not None else None

        pct = dist_loss / pumped * 100 if dist_loss is not None and pumped else None
        daily_loss = dist_loss / det_days if dist_loss is not None and det_days else None

        def r(v):
            return None if v is None else round(v, 2)

        results["water_balance"] = {
            "Detected Period (Days)": det_days,
            "Period Start Date": det_start,
            "Period End Date": det_end,
            "Kindasa Inflow (m³)": r(kindasa),
            "NWC Inflow (m³)": r(nwc),
            "Total Inflow (m³)": r(total_inflow),
            "Total Pumped Water (m³)": r(pumped),
            "Customer Consumption (m³)": r(consumption),
            "Building Flowmeter (m³)": r(building),
            "Distribution / Unknown Loss (m³)": r(dist_loss),
            "Average Daily Loss (m³/day)": r(daily_loss),
            "NRW Percentage (%)": r(pct),
            "Estimated Loss Cost (SAR)": r(loss_cost),
        }

    # 2. القيم الشاذة في التدفق اليومي (مرتفعة جداً أو سالبة)
    flow_df = safe_read_sheet(book, "Flowmeter Inflows", warn)
    if flow_df is not None:
        if "DATE" not in flow_df.columns:
            warn.append("عمود DATE غير موجود في 'Flowmeter Inflows'.")
        else:
            flow_df["DATE"] = pd.to_datetime(flow_df["DATE"], errors="coerce")
            flow_df = flow_df.dropna(subset=["DATE"]).copy()
            rows = []
            for col in [c for c in flow_df.columns if c != "DATE"]:
                s = to_number(flow_df[col])
                if s.notna().sum() < 5:
                    continue
                flow_df[col] = s
                median = s[s > 0].median()
                if pd.isna(median):
                    continue
                high = s > median * 10 if median > 100 else pd.Series(False, index=s.index)
                for mask, cause in [(high, "قيمة أعلى من 10 أضعاف الوسيط: تحقق من الإدخال"),
                                    (s < 0, "قيمة سالبة: تدفق عكسي أو خطأ إدخال")]:
                    for idx in s[mask].index:
                        rows.append({
                            "Date": flow_df.at[idx, "DATE"].strftime("%Y-%m-%d"),
                            "Column": col,
                            "Recorded Value (m³)": round(float(s.at[idx]), 2),
                            "Normal Median (m³)": round(float(median), 2),
                            "Likely Cause": cause,
                        })
            results["outliers"] = pd.DataFrame(rows)
            results["flow_daily"] = flow_df

    # 3. العملاء والعدادات الصفرية والمحطات
    analysis_df = safe_read_sheet(book, "Analysis", warn)
    if analysis_df is not None and len(analysis_df.columns) >= 4:
        sub = analysis_df.iloc[:, :4].copy()
        sub.columns = ["Land No", "Customer Name", "Zone", "Total Consumption (m³)"]
        sub["Total Consumption (m³)"] = to_number(sub["Total Consumption (m³)"])
        sub = sub.dropna(subset=["Land No", "Total Consumption (m³)"])
        sub = sub[~sub["Land No"].astype(str).str.contains("total|مجموع|إجمالي", case=False)].copy()
        dup = int(sub["Land No"].duplicated().sum())
        if dup:
            warn.append(f"{dup} صف برقم أرض مكرر في 'Analysis' (قد تكون عدة عدادات).")

        total = sub["Total Consumption (m³)"].sum()
        top10 = sub.nlargest(10, "Total Consumption (m³)").copy()
        if total > 0:
            top10["Share (%)"] = (top10["Total Consumption (m³)"] / total * 100).round(2)
        results["top_clients"] = top10
        results["zero_meters"] = sub[sub["Total Consumption (m³)"] == 0].copy()

        sub["Station_DMA"] = sub["Zone"].map(map_station)
        unknown = sub.loc[sub["Station_DMA"] == "أخرى / غير مصنّفة", "Zone"].astype(str).unique()
        if len(unknown):
           warn.append(f"مناطق غير مصنّفة: {', '.join(str(x) for x in unknown[:10])}")
        results["dma_summary"] = (
            sub.groupby("Station_DMA", as_index=False)
            .agg(Meters_Count=("Land No", "count"),
                 Consumption_m3=("Total Consumption (m³)", "sum"))
            .sort_values("Consumption_m3", ascending=False)
        )

    # 4. التوقف المفاجئ والانخفاض 30% فأكثر
    cons_df = safe_read_sheet(book, "MonthConsumptionsAve", warn)
    if cons_df is not None and len(cons_df.columns) >= 16:
        ids = [c for c in ["Land No", "Meter Size", "CR Customer Name", "Phase", "Connection No"]
               if c in cons_df.columns]
        month_cols = [
            c for c in cons_df.columns[12:]
            if not re.search("unnamed|total|ave|avg|remark|comment", str(c), re.I)
            and to_number(cons_df[c]).notna().sum() > 10
        ]
        if len(month_cols) < 4:
            warn.append("أقل من 4 أعمدة شهرية صالحة في 'MonthConsumptionsAve'.")
        else:
            months = cons_df[month_cols].apply(to_number)
            latest_col, prev_cols = month_cols[-1], month_cols[-4:-1]
            warn.append(f"الشهر المحلَّل: {latest_col} مقارنة بـ {list(map(str, prev_cols))}")

            if period_days:
                missing = [c for c in month_cols[-4:] if not period_days.get(c)]
                if missing:
                    warn.append(f"أيام القراءة ناقصة للأعمدة {missing}؛ لم يتم التوحيد اليومي.")
                    days = pd.Series(1.0, index=month_cols[-4:])
                    ref_days = 1.0
                else:
                    days = pd.Series({c: float(period_days[c]) for c in month_cols[-4:]})
                    ref_days = days[latest_col]
            else:
                warn.append("لم تحدد period_days للأشهر السابقة: تأكد أن فترات القراءة متساوية.")
                days = pd.Series(1.0, index=month_cols[-4:])
                ref_days = 1.0

            prev = months[prev_cols].div(days[prev_cols], axis=1).mean(axis=1) * ref_days
            latest = months[latest_col]
            base = cons_df[ids].copy()
            base["Prev_3M_Avg"] = prev.round(2)
            base["Latest_Consumption"] = latest
            base["Drop_Percent"] = ((latest - prev) / prev.where(prev > 0) * 100).round(1)
            base["Reference_Month"] = str(latest_col)
            active = prev > 1
            real_row = cons_df[ids[0]].notna() if ids else pd.Series(True, index=cons_df.index)

            miss = base[real_row & active & latest.isna()].copy()
            miss["Diagnosis"] = "لا توجد قراءة: تحقق من الموقع"
            results["missing_readings"] = miss

            neg = base[real_row & (latest < 0)].copy()
            neg["Diagnosis"] = "استهلاك سالب: تدفق عكسي أو تبديل عداد أو خطأ قراءة"
            results["negative_consumption"] = neg

            sz = base[real_row & active & (latest == 0)].copy()
            sz["Diagnosis"] = "صفر مفاجئ (توقف عداد أو إغلاق أو عدم استخدام)"
            results["sudden_zeros"] = sz.sort_values("Prev_3M_Avg", ascending=False)

            drops = base[real_row & active & (latest > 0) & (base["Drop_Percent"] <= -30)].copy()
            drops["Missing_Volume_Est (m³)"] = (drops["Prev_3M_Avg"] - drops["Latest_Consumption"]).round(2)
            drops["Diagnosis"] = "انخفاض 30% فأكثر (تباطؤ عداد أو تغير استخدام): يحتاج فحص"
            results["consumption_drops"] = drops.sort_values("Missing_Volume_Est (m³)", ascending=False)
    elif cons_df is not None:
        warn.append("ورقة 'MonthConsumptionsAve' أعمدتها أقل من المتوقع.")

    # 5. إنذارات AMR
    amr_df = safe_read_sheet(book, "AMR", warn)
    if amr_df is not None:
        by_name = {str(c).lower(): c for c in amr_df.columns}
        alarm_col = next((by_name[n] for n in ["comments", "alarm", "unnamed: 4"] if n in by_name), None)
        if alarm_col is None and len(amr_df.columns) >= 5:
            alarm_col = amr_df.columns[4]
        if alarm_col is None:
            warn.append("لم يتم تحديد عمود الإنذارات في 'AMR'.")
        else:
            warn.append(f"عمود الإنذارات المستخدم في AMR: '{alarm_col}'")
            text = amr_df[alarm_col].fillna("").astype(str).str.strip()
            valid = amr_df[~text.isin(["", "0", "0.0"])]
            keep = [by_name[n] for n in ["land number", "rfid", "reading", "size"]
                    if n in by_name and by_name[n] != alarm_col]
            results["amr_alarms"] = valid[keep + [alarm_col]].rename(columns={alarm_col: "AMR_Alarm_Note"})

    # 6. أعمار العدادات
    rep_df = safe_read_sheet(book, "Replacement-MasterList", warn)
    if rep_df is not None:
        if "Year Manufactured2" not in rep_df.columns:
            warn.append("عمود 'Year Manufactured2' غير موجود.")
        else:
            year = to_number(rep_df["Year Manufactured2"])
            bad = year.notna() & ~year.between(1980, current_year)
            if bad.any():
                warn.append(f"{int(bad.sum())} عداد بسنة صنع غير منطقية، تم استبعادها.")
            rep_df["Year Manufactured2"] = year.where(~bad)
            rep_df["Meter_Age_Years"] = current_year - rep_df["Year Manufactured2"]
            aging = rep_df[rep_df["Meter_Age_Years"] >= min_age_years]
            keep = [c for c in ["Land No.", "Current Meter #", "Current Meter Size", "Meter Brand2",
                                "Year Manufactured2", "Meter_Age_Years", "Remarks"] if c in aging.columns]
            results["aging_meters"] = aging[keep].sort_values("Meter_Age_Years", ascending=False)

    return results


def export_summary_excel(results, ai_report_text, ili_info=None):
    """توليد ملف إكسل مختصر جاهز للأرشفة والإرسال للإدارة."""
    output = io.BytesIO()
    with pd.ExcelWriter(output, engine="openpyxl") as writer:
        items = list(results["water_balance"].items()) + list((ili_info or {}).items())
        pd.DataFrame(items, columns=["Metric", "Value"]).to_excel(
            writer, sheet_name="1_Water_Balance_ILI", index=False)

        sheets = [
            ("outliers", "2_Data_Outliers"), ("dma_summary", "3_DMA_Stations"),
            ("top_clients", "4_Top10_Clients"), ("sudden_zeros", "5_Sudden_Zeros"),
            ("consumption_drops", "6_Drops_Over_30pct"), ("amr_alarms", "7_AMR_Alarms"),
            ("aging_meters", "8_Aging_Meters"), ("missing_readings", "10_Missing_Readings"),
            ("negative_consumption", "11_Negative_Values"),
        ]
        for key, name in sheets:
            df = results.get(key)
            if df is not None and not df.empty:
                df.to_excel(writer, sheet_name=name, index=False)

        text = str(ai_report_text or "")
        step = EXCEL_CELL_LIMIT
        parts = [text[i:i + step] for i in range(0, len(text), step)] or [""]
        parts = [" " + p[:step - 1] if p.startswith("=") else p for p in parts]
        pd.DataFrame({"AI_Executive_Report": parts}).to_excel(
            writer, sheet_name="9_AI_Agent_Report", index=False)

        if results.get("warnings"):
            pd.DataFrame({"Warning": results["warnings"]}).to_excel(
                writer, sheet_name="0_Warnings", index=False)

    output.seek(0)
    return output
