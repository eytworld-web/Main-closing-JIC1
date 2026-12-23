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


def analyze_jic1_workbook(uploaded_file, period_days=None, min_age_years=6,
                          current_year=None):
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
        "amr_alarms", "aging_meters", "dma_summary", "flow_daily",
        "missing_readings", "negative_consumption"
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
    if source_df is not None:
        src = source_df.copy()
        if "Meter Size Updated" in src.columns:
            src["Meter Size"] = src["Meter Size Updated"].combine_first(src.get("Meter Size"))
        if "Meter Serial Updated" in src.columns:
            src["Meter Serial"] = src["Meter Serial Updated"].combine_first(src.get("Meter Serial"))
        if "Connection Size" in src.columns and "Connection size" not in src.columns:
            src["Connection size"] = src["Connection Size"]

        keep_src = [
            c for c in [
                "Land No", "Meter Size", "Meter Serial",
                "CR Customer Name", "Phase", "Connection No",
            ] if c in src.columns
        ]
        ref = src[keep_src].copy()
        if "Meter Serial" in ref.columns:
            ref["Serial_Key"] = ref["Meter Serial"].astype(str).str.strip().str.upper()
            source_by_serial = ref.dropna(subset=["Meter Serial"]).drop_duplicates(subset=["Serial_Key"])
        if "Land No" in ref.columns:
            ref["Land_Key"] = ref["Land No"].astype(str).str.strip().str.upper()
            source_by_land = ref.dropna(subset=["Land No"]).drop_duplicates(subset=["Land_Key"])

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
            values = to_number(match[col]).dropna
