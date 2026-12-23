import io
import re

import numpy as np
import pandas as pd

EXCEL_CELL_LIMIT = 32767

# عبارات تدل على أن العداد مسحوب أو تمت إزالته أو موجود في المكتب/المستودع
OFFICE_REMOVED_KEYWORDS = [
    # عربي
    "إزالة", "ازالة", "مزال", "أزيل", "أُزيل", "ازاله", "تمت ازالة", "تمت إزالة",
    "المكتب", "مكتب", "في المكتب", "مسحوب", "سحب", "تم سحبه",
    "هدم", "ملغي", "إلغاء", "الغاء", "مفكوك", "مخزن", "المستودع", "مستودع",
    # إنجليزي
    "removed", "remove", "office", "in office", "at office",
    "demolished", "dismantled", "withdrawn", "pulled out",
    "canceled", "cancelled", "store", "warehouse",
    "decommissioned", "out of service", "disconnected",
]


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

    reading_cols = [
        c for c in df.columns
        if c != "DATE" and "TEMP" not in str(c).upper()
    ]
    if not reading_cols:
        return None, None, None

    numeric_readings = df[reading_cols].apply(to_number)
    has_reading = numeric_readings.gt(0).any(axis=1)
    active_dates = df.loc[has_reading, "DATE"].sort_values()

    if active_dates.empty:
        warnings.append(f"لا توجد قراءات فعلية في '{sheet_name}'.")
        return None, None, None

    start_date = active_dates.iloc[0]
    end_date = active_dates.iloc[-1]
    days_diff = int((end_date - start_date).days)
    period_days = days_diff if days_diff > 0 else len(active_dates)

    return period_days, start_date.strftime("%Y-%m-%d"), end_date.strftime("%Y-%m-%d")


def calculate_ili(annual_real_loss_m3, mains_length_km, connections, avg_pressure_m,
                  private_pipe_length_km=0.0):
    """
    UARL (L/day) = (18*Lm + 0.8*Nc + 25*Lp) * P
    annual_real_loss_m3: الفاقد الحقيقي السنوي فقط (بدون الفاقد الظاهري).
    avg_pressure_m: بالمتر (1 bar ≈ 10.197 m)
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
    z = re.sub(r"\.0$", "", z)
    z = re.sub(r"^zone[ \-_]*", "", z)
    compact = z.replace(" ", "")
    if "housing" in compact or compact in {"1", "2", "1/h", "3north", "3n"}:
        return "Station 1 (Location 1: Housing, 1, 2, 3 North)"
    if compact in {"3south", "3s", "4", "5"}:
        return "Station 3 (Location 2: 3 South, 4, 5)"
    return "أخرى / غير مصنّفة"


def clean_serial(val):
    if pd.isna(val):
        return ""
    s = str(val).strip().upper()
    s = re.sub(r"\.0$", "", s)
    return s


def is_office_or_removed_note(note_text):
    t = str(note_text).strip().lower()
    if not t or t in {"0", "0.0", "nan"}:
        return False
    return any(k in t for k in OFFICE_REMOVED_KEYWORDS)


def classify_amr_alarm(alarm_text):
    """
    تصنيف إنذارات نظام AMR بناءً على أكواد كتالوج DIEHL HYDRUS الرسمية
    (C1, E1, E4, E5, E7, A1, A3, A4, A5, A6, A7, A9) وتحديد توصية المصنّع والأولوية.
    """
    t = str(alarm_text).strip().lower()
    if not t or t in {"0", "0.0", "nan"}:
        return "لا يوجد إنذار نظام", "منخفضة"

    # توحيد الصيغ المركّبة مثل E-7-A-1 إلى رموز سهلة الالتقاط
    norm = re.sub(r"[^a-z0-9]+", " ", t)
    tokens = set(norm.split())

    # 1. أعطال حتمية تستوجب التغيير الفوري (C1, E4, Main Hardware Alarm)
    if "c1" in tokens or "flash" in t or "ram" in t:
        return "تغيير العداد فوراً — تلف ذاكرة Flash/RAM (كود C1 الرسمي)", "عالية جداً - تغيير"
    if (
        "e4" in tokens
        or "main hardware" in t
        or "hardware" in t
        or "hw alarm" in t
        or "transducer" in t
        or "fatal" in t
    ):
        return "تغيير/فحص العداد فوراً — خطأ عتاد أو محوّل موجات فوق صوتية (كود E4 الرسمي)", "عالية جداً - تغيير"

    # 2. تلاعب / تداخل مغناطيسي
    if any(k in t for k in ["tamper", "magnet", "fraud"]):
        return "فحص ميداني فوري — اشتباه تلاعب أو تداخل مغناطيسي", "عالية جداً"

    # 3. بطارية منخفضة (A9) — غير قابلة للاستبدال حسب كتالوج HYDRUS
    if "a9" in tokens or any(k in t for k in ["battery", "batt", "low bat"]):
        return "جدولة استبدال العداد — بطارية ليثيوم منخفضة غير قابلة للاستبدال (كود A9)", "عالية - تغيير"

    # 4. أعطال قياس أو حساسات (A4, E1)
    if "a4" in tokens:
        return "فحص العداد وترشيحه للاستبدال — خلل في القياس فوق الصوتي/الحرارة (كود A4)", "عالية"
    if "e1" in tokens or "temperature measurement" in t:
        return "فحص العداد — خطأ قياس حرارة أو قصر بالحساس (كود E1)", "عالية"

    # 5. تدفق عكسي (A1)
    if "a1" in tokens or any(k in t for k in ["reverse", "backflow"]):
        return "فحص صمام عدم الرجوع (NRV) واتجاه تركيب السهم (كود A1)", "عالية"

    # 6. هواء في مسار القياس (A7, E7) — العداد لا يحسب حجماً عند وجود هواء
    if "a7" in tokens or "e7" in tokens or "air" in t or "empty pipe" in t:
        return "معالجة الهواء/ضغط الخط فوراً — وجود هواء يمنع قياس الحجم (كود E7/A7)", "عالية"

    # 7. تسرب (A5) / عدم استهلاك (A3)
    if "a5" in tokens or any(k in t for k in ["leak", "burst", "continuous"]):
        return "إشعار العميل وفحص احتمال تسرب داخلي أو بالتوصيلة (كود A5)", "متوسطة"
    if "a3" in tokens or any(k in t for k in ["no usage", "no consumption", "not counting", "stuck", "zero"]):
        return "فحص موقعي للتأكد من توقف العداد أو إغلاق المنشأة (كود A3)", "متوسطة"

    # 8. حرارة منخفضة (A6) أو تكرار قراءة (E5)
    if "e5" in tokens or "frequent" in t:
        return "تقليل تكرار القراءة اللاسلكية — لا يحتاج تغييراً (كود E5)", "منخفضة"
    if "a6" in tokens:
        return "التحقق من حساس الحرارة — حرارة أقل من 3°C (كود A6)", "منخفضة"

    return "مراجعة فنية للإنذار حسب دليل DIEHL HYDRUS", "متوسطة"


def analyze_jic1_workbook(uploaded_file, period_days=None, min_age_years=6,
                          drop_threshold_pct=20, current_year=None):
    """
    تحليل شامل لملف الإغلاق الشهري لمدينة جدة الصناعية الأولى (JIC1).
    ملاحظة: يتم تجاهل ورقة 'Billing' بالكامل لأنها مخصصة لموظف الفوترة فقط.
    """
    current_year = current_year or pd.Timestamp.today().year
    results = {
        "water_balance": {},
        "warnings": [],
        "detected_period_days": None,
        "period_start_date": None,
        "period_end_date": None,
    }
    for key in [
        "outliers", "top_clients", "zero_meters", "sudden_zeros", "consumption_drops",
        "amr_alarms", "removed_office_meters", "aging_meters", "dma_summary",
        "unclassified_meters", "flow_daily", "missing_readings", "negative_consumption",
    ]:
        results[key] = pd.DataFrame()
    warn = results["warnings"]

    try:
        book = pd.ExcelFile(uploaded_file)
    except Exception as e:
        warn.append(f"تعذر فتح ملف الإكسل: {e}")
        return results

    # 0. اكتشاف عدد أيام الفترة تلقائياً من Flowmeter Readings 2
    det_days, det_start, det_end = detect_period_days_from_flowmeter(book, warn)
    results["detected_period_days"] = det_days
    results["period_start_date"] = det_start
    results["period_end_date"] = det_end
    if det_days:
        warn.append(
            f"تم حساب عدد أيام الفترة تلقائياً من 'Flowmeter Readings 2': "
            f"{det_days} يوماً ({det_start} إلى {det_end})."
        )

    # مرجع البيانات الأساسي من ورقة Source
    source_df = safe_read_sheet(book, "Source", warn)
    source_by_serial = None
    source_by_land = None
    active_source_serials = set()

    if source_df is not None:
        src = source_df.copy()
        if "Meter Size Updated" in src.columns:
            src["Meter Size"] = src["Meter Size Updated"].combine_first(src.get("Meter Size"))
        if "Meter Serial Updated" in src.columns:
            src["Meter Serial"] = src["Meter Serial Updated"].combine_first(src.get("Meter Serial"))

        if "Meter Serial" in src.columns:
            src["Serial_Key"] = src["Meter Serial"].map(clean_serial)
            active_source_serials = {s for s in src["Serial_Key"] if s and s != "NAN"}

        keep_src = [
            c for c in [
                "Land No", "Meter Size", "Meter Serial",
                "CR Customer Name", "Phase", "Connection No",
            ] if c in src.columns
        ]
        ref = src[keep_src].copy()
        if "Meter Serial" in ref.columns:
            ref["Serial_Key"] = ref["Meter Serial"].map(clean_serial)
            source_by_serial = ref[ref["Serial_Key"] != ""].drop_duplicates(subset=["Serial_Key"])
        if "Land No" in ref.columns:
            ref["Land_Key"] = ref["Land No"].astype(str).str.strip().str.upper()
            source_by_land = ref.dropna(subset=["Land No"]).drop_duplicates(subset=["Land_Key"])

    # قراءة أرقام العدادات المستبدلة مبكراً لاستخدامها في كل من AMR و Replacement-MasterList
    rep_df = safe_read_sheet(book, "Replacement-MasterList", warn)
    replaced_serials = set()
    if rep_df is not None and "Previous Meter #" in rep_df.columns:
        replaced_serials = {
            s for s in rep_df["Previous Meter #"].map(clean_serial)
            if s and s != "NAN"
        }

    # 1. ميزان المياه + مطابقة قراءة كنداسة اليدوية (عتبة 1.5%)
    loss_df = safe_read_sheet(book, "Loss Calculation", warn)
    if loss_df is not None and len(loss_df.columns) >= 2:
        label_col = loss_df.columns[0]
        qty_col = next((c for c in loss_df.columns if "Quantity" in str(c) or "m³" in str(c)), None)
        if qty_col is None and len(loss_df.columns) >= 3:
            qty_col = loss_df.columns[2]
            warn.append(f"عمود الكمية غير معروف بالاسم، استُخدم العمود '{qty_col}'.")
        qty_idx = list(loss_df.columns).index(qty_col) if qty_col in loss_df.columns else 2
        manual_col = loss_df.columns[qty_idx + 1] if qty_idx + 1 < len(loss_df.columns) else None
        cost_col = next((c for c in loss_df.columns if "Cost" in str(c)), None)
        labels = loss_df[label_col].astype(str).str.strip()

        def get_val(pattern, col=qty_col):
            if col is None:
                return None
            match = loss_df[labels.str.contains(pattern, case=False, na=False, regex=True)]
            values = to_number(match[col]).dropna()
            if values.empty:
                return None
            return float(values.iloc[0])

        kindasa = get_val("KINDASA INFLOW|Total Kindasa|^Kindasa$")
        kindasa_manual = get_val("KINDASA INFLOW|Total Kindasa|^Kindasa$", manual_col) if manual_col else None
        nwc = get_val("NWC INFLOW|Total NWC|^NWC$")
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

        kindasa_diff_pct = None
        if kindasa is not None and kindasa_manual is not None and kindasa > 0:
            kindasa_diff = kindasa_manual - kindasa
            kindasa_diff_pct = abs(kindasa_diff) / kindasa * 100
            if kindasa_diff_pct < 1.5:
                warn.append(
                    f"✅ مطابقة كنداسة: الفرق بين القراءة اليدوية ({kindasa_manual:,.0f} م³) وحسبتنا ({kindasa:,.0f} م³) "
                    f"هو {kindasa_diff:,.0f} م³ ({kindasa_diff_pct:.2f}%) — مقبول وضمن حد 1.5%."
                )
            else:
                warn.append(
                    f"⚠️ تنبيه مطابقة كنداسة: الفرق بين القراءة اليدوية ({kindasa_manual:,.0f} م³) وحسبتنا ({kindasa:,.0f} م³) "
                    f"هو {kindasa_diff:,.0f} م³ ({kindasa_diff_pct:.2f}%) — تجاوز 1.5% ويحتاج مراجعة!"
                )

        def r(v):
            return None if v is None else round(v, 2)

        results["water_balance"] = {
            "Detected Period (Days)": det_days,
            "Period Start Date": det_start,
            "Period End Date": det_end,
            "Kindasa Inflow (m³)": r(kindasa),
            "Kindasa Manual Reading (m³)": r(kindasa_manual),
            "Kindasa Diff (%)": r(kindasa_diff_pct),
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
                for mask, cause in [
                    (high, "قيمة أعلى من 10 أضعاف الوسيط: تحقق من الإدخال"),
                    (s < 0, "قيمة سالبة: تدفق عكسي أو خطأ إدخال"),
                ]:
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
        results["unclassified_meters"] = sub[sub["Station_DMA"] == "أخرى / غير مصنّفة"].copy()
        unknown = sub.loc[sub["Station_DMA"] == "أخرى / غير مصنّفة", "Zone"].astype(str).unique()
        if len(unknown):
            warn.append(f"مناطق غير مصنّفة: {', '.join(str(x) for x in unknown[:10])}")
        results["dma_summary"] = (
            sub.groupby("Station_DMA", as_index=False)
            .agg(Meters_Count=("Land No", "count"),
                 Consumption_m3=("Total Consumption (m³)", "sum"))
            .sort_values("Consumption_m3", ascending=False)
        )

    # 4. التوقف المفاجئ والانخفاض >= drop_threshold_pct% من ورقة Comparison
    comp_df = safe_read_sheet(book, "Comparison", warn)
    if comp_df is not None and len(comp_df.columns) >= 5:
        by_lower = {str(c).lower(): c for c in comp_df.columns}
        land_col = next((by_lower[k] for k in by_lower if "land" in k), None)
        serial_col = next((by_lower[k] for k in by_lower if "serial" in k), None)

        # استبعاد أي أعمدة متوسطات/فروق/نسب مئوية حتى نلتقط الاستهلاك الشهري الفعلي فقط
        month_cols = [
            c for c in comp_df.columns
            if not re.search(
                r"land|serial|name|size|phase|connection|rfid|remark|comment|diff|unnamed|total|avg|ave|average|percent|%",
                str(c), re.I,
            )
            and to_number(comp_df[c]).notna().sum() > 10
        ]

        if len(month_cols) < 2:
            warn.append("أقل من عمودين شهريين صالحين في ورقة 'Comparison'.")
        else:
            months = comp_df[month_cols].apply(to_number)
            latest_col = month_cols[-1]
            prev_cols = month_cols[-4:-1] if len(month_cols) >= 4 else month_cols[:-1]
            warn.append(
                f"تحليل 'Comparison': الشهر الأخير '{latest_col}' مقارنة بـ {list(map(str, prev_cols))} "
                f"(عتبة الانخفاض: {drop_threshold_pct}%)"
            )

            prev = months[prev_cols].mean(axis=1)
            latest = months[latest_col]

            base = pd.DataFrame(index=comp_df.index)
            if land_col:
                base["Land No"] = comp_df[land_col]
            if serial_col:
                base["Meter Serial"] = comp_df[serial_col]

            meta_cols = ["Meter Size", "CR Customer Name", "Phase", "Connection No"]
            if source_by_serial is not None and serial_col:
                base["Serial_Key"] = comp_df[serial_col].map(clean_serial)
                merge_cols = ["Serial_Key"] + [c for c in meta_cols if c in source_by_serial.columns]
                base = base.merge(source_by_serial[merge_cols], on="Serial_Key", how="left").drop(columns=["Serial_Key"])
            elif source_by_land is not None and land_col:
                base["Land_Key"] = comp_df[land_col].astype(str).str.strip().str.upper()
                merge_cols = ["Land_Key"] + [c for c in meta_cols if c in source_by_land.columns]
                base = base.merge(source_by_land[merge_cols], on="Land_Key", how="left").drop(columns=["Land_Key"])

            base["Prev_Avg"] = prev.round(2).values
            base["Latest_Consumption"] = latest.values
            base["Drop_Percent"] = ((latest - prev) / prev.where(prev > 0) * 100).round(1).values
            base["Reference_Month"] = str(latest_col)

            active = prev.values > 1
            real_row = base["Land No"].notna().values if "Land No" in base.columns else np.ones(len(base), dtype=bool)

            miss = base[real_row & active & np.isnan(base["Latest_Consumption"].values)].copy()
            miss["Diagnosis"] = "لا توجد قراءة: تحقق من الموقع"
            results["missing_readings"] = miss

            neg = base[real_row & (base["Latest_Consumption"].values < 0)].copy()
            neg["Diagnosis"] = "استهلاك سالب: تدفق عكسي أو تبديل عداد أو خطأ قراءة"
            results["negative_consumption"] = neg

            sz = base[real_row & active & (base["Latest_Consumption"].values == 0)].copy()
            sz["Diagnosis"] = "صفر مفاجئ (توقف عداد أو إغلاق أو عدم استخدام)"
            results["sudden_zeros"] = sz.sort_values("Prev_Avg", ascending=False)

            drops = base[
                real_row & active & (base["Latest_Consumption"].values > 0)
                & (base["Drop_Percent"].values <= -abs(float(drop_threshold_pct)))
            ].copy()
            drops["Missing_Volume_Est (m³)"] = (drops["Prev_Avg"] - drops["Latest_Consumption"]).round(2)
            drops["Diagnosis"] = f"انخفاض {drop_threshold_pct}% فأكثر (تباطؤ عداد أو تغير استخدام): يحتاج فحص"
            results["consumption_drops"] = drops.sort_values("Missing_Volume_Est (m³)", ascending=False)

    # 5. ورقة AMR: إنذارات الموقع الفعلية فقط + فصل قائمة المكتب/المزالة/المستبدلة
    amr_df = safe_read_sheet(book, "AMR", warn)
    if amr_df is not None:
        by_name = {str(c).lower(): c for c in amr_df.columns}
        land_amr_col = by_name.get("land number")
        rfid_amr_col = by_name.get("rfid")
        sys_alarm_col = "Unnamed: 4" if "Unnamed: 4" in amr_df.columns else (amr_df.columns[4] if len(amr_df.columns) >= 5 else None)
        eng_note_col = next((by_name[n] for n in ["comments", "comment", "notes", "remarks"] if n in by_name), None)

        if sys_alarm_col or eng_note_col:
            s_alarm = amr_df[sys_alarm_col].fillna("").astype(str).str.strip() if sys_alarm_col else pd.Series("", index=amr_df.index)
            e_note = amr_df[eng_note_col].fillna("").astype(str).str.strip() if eng_note_col else pd.Series("", index=amr_df.index)
            land_vals = amr_df[land_amr_col].fillna("").astype(str).str.strip() if land_amr_col else pd.Series("", index=amr_df.index)
            rfid_vals = amr_df[rfid_amr_col].map(clean_serial) if rfid_amr_col else pd.Series("", index=amr_df.index)

            no_land = land_vals.isin(["", "0", "0.0", "nan", "None"])
            is_replaced = rfid_vals.isin(replaced_serials) if replaced_serials else pd.Series(False, index=amr_df.index)
            is_office_note = e_note.map(is_office_or_removed_note)
            is_removed_or_office = no_land | is_replaced | is_office_note

            base_cols = [by_name[n] for n in ["land number", "rfid", "reading", "size"] if n in by_name]

            # أ) قائمة المكتب / المزالة من الموقع / المستبدلة
            rem_df = amr_df[is_removed_or_office].copy()
            if not rem_df.empty:
                rem_out = rem_df[base_cols].copy()
                rem_out["System_Alarm"] = s_alarm.loc[rem_df.index]
                rem_out["Engineer_Note"] = e_note.loc[rem_df.index]

                reasons = []
                for idx in rem_df.index:
                    r_list = []
                    if no_land.loc[idx]:
                        r_list.append("بدون رقم قطعة (غير موجود بالموقع)")
                    if is_replaced.loc[idx]:
                        r_list.append("مستبدل في Replacement-MasterList")
                    if is_office_note.loc[idx]:
                        r_list.append("إزالة/سحب/في المكتب حسب الملاحظة")
                    reasons.append(" | ".join(r_list))
                rem_out["Removal_Reason"] = reasons
                results["removed_office_meters"] = rem_out

            # ب) جدول إنذارات الموقع الفعلية فقط (يحتوي على System_Alarm حقيقي)
            has_real_alarm = ~s_alarm.isin(["", "0", "0.0", "nan", "None"])
            active_alarms = amr_df[~is_removed_or_office & has_real_alarm].copy()
            if not active_alarms.empty:
                out = active_alarms[base_cols].copy()
                out["System_Alarm"] = s_alarm.loc[active_alarms.index]
                out["Engineer_Note"] = e_note.loc[active_alarms.index]

                classified = out["System_Alarm"].map(classify_amr_alarm)
                out["Manufacturer_Action"] = [x[0] for x in classified]
                out["Priority"] = [x[1] for x in classified]

                priority_rank = {
                    "عالية جداً - تغيير": 1,
                    "عالية جداً": 2,
                    "عالية - تغيير": 3,
                    "عالية": 4,
                    "متوسطة": 5,
                    "منخفضة": 6,
                }
                out["_rank"] = out["Priority"].map(priority_rank).fillna(9)
                out = out.sort_values("_rank").drop(columns=["_rank"])
                results["amr_alarms"] = out
        else:
            warn.append("لم يتم تحديد أعمدة إنذارات النظام أو الملاحظات في 'AMR'.")

    # 6. أعمار العدادات من Replacement-MasterList (مع فلترة Source وإعادة تسمية سبب تغيير القديم)
    if rep_df is not None:
        if "Year Manufactured2" not in rep_df.columns or "Current Meter #" not in rep_df.columns:
            warn.append("عمود 'Year Manufactured2' أو 'Current Meter #' غير موجود في 'Replacement-MasterList'.")
        else:
            rep = rep_df.copy()
            rep["Current_Serial_Key"] = rep["Current Meter #"].map(clean_serial)

            if active_source_serials:
                rep = rep[rep["Current_Serial_Key"].isin(active_source_serials)].copy()
            if replaced_serials:
                rep = rep[~rep["Current_Serial_Key"].isin(replaced_serials)].copy()

            year = to_number(rep["Year Manufactured2"])
            bad = year.notna() & ~year.between(1980, current_year)
            if bad.any():
                warn.append(f"{int(bad.sum())} عداد فعال بسنة صنع غير منطقية، تم استبعادها.")
            rep["Year Manufactured2"] = year.where(~bad)
            rep["Meter_Age_Years"] = current_year - rep["Year Manufactured2"]
            aging = rep[rep["Meter_Age_Years"] >= min_age_years]
            keep = [
                c for c in [
                    "Land No.", "Current Meter #", "Current Meter Size", "Meter Brand2",
                    "Year Manufactured2", "Meter_Age_Years", "Remarks"
                ] if c in aging.columns
            ]
            out_aging = aging[keep].sort_values("Meter_Age_Years", ascending=False).copy()
            if "Remarks" in out_aging.columns:
                out_aging = out_aging.rename(columns={"Remarks": "Previous_Replacement_Reason"})
            results["aging_meters"] = out_aging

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
            ("unclassified_meters", "3b_Unclassified_DMA"),
            ("top_clients", "4_Top10_Clients"), ("sudden_zeros", "5_Sudden_Zeros"),
            ("consumption_drops", "6_Drops_Alert"), ("amr_alarms", "7_AMR_Alarms"),
            ("removed_office_meters", "7b_Removed_In_Office"),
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
