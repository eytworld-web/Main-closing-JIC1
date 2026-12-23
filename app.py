import streamlit as st
from analyzer import analyze_jic1_workbook, calculate_ili, export_summary_excel
from agent import generate_nrw_diagnosis

st.set_page_config(
    page_title="وكيل تحليل فواقد المياه - JIC1",
    page_icon="💧",
    layout="wide",
)

st.title("💧 وكيل تحليل فواقد المياه (NRW) — JIC1")
st.caption("مبني وفق مخطط تدفق JIC1: كنداسة/NWC ← خزان الموقع 1 ← محطة 1 (Housing, 1, 2, 3N) ومحطة 2 ← محطة 3 (3S, 4, 5).")

with st.sidebar:
    st.header("1. الإعدادات والملف")
    api_key = st.text_input(
        "مفتاح Gemini API",
        type="password",
        value=st.secrets.get("GEMINI_API_KEY", "") if hasattr(st, "secrets") else "",
    )
    uploaded_file = st.file_uploader("ارفع ملف الإغلاق الشهري (.xlsx)", type=["xlsx"])

    st.divider()
    st.header("2. مدخلات مؤشر ILI (اختياري)")
    mains_km = st.number_input("طول الشبكة (كم)", min_value=0.0, value=0.0, step=1.0)
    connections = st.number_input("عدد التوصيلات النشطة", min_value=0, value=1118, step=10)
    pressure_loc1_bar = st.number_input("متوسط الضغط - الموقع 1 (بار)", min_value=0.0, value=0.0, step=0.1, format="%.2f")
    pressure_loc2_bar = st.number_input("متوسط الضغط - الموقع 2 (بار)", min_value=0.0, value=0.0, step=0.1, format="%.2f")

if uploaded_file is None:
    st.info("👈 ابدأ برفع ملف الإكسل من القائمة الجانبية.")
    st.stop()

with st.spinner("جاري قراءة الأوراق وتحليل البيانات..."):
    results = analyze_jic1_workbook(uploaded_file)

for w in results["warnings"]:
    st.warning(w)

wb = results["water_balance"]
ili_info = None
if wb:
    det_days = results.get("detected_period_days") or 30
    dist_loss_val = wb.get("Distribution / Unknown Loss (m³)")
    annual_loss_est = (dist_loss_val * 365.0 / det_days) if dist_loss_val is not None else None

    # حساب متوسط الضغط بالبار ثم تحويله إلى متر (1 bar ≈ 10.197 m)
    active_pressures = [p for p in [pressure_loc1_bar, pressure_loc2_bar] if p > 0]
    avg_pressure_bar = sum(active_pressures) / len(active_pressures) if active_pressures else 0.0
    avg_pressure_m = avg_pressure_bar * 10.197

    ili_info = calculate_ili(annual_loss_est, mains_km, connections, avg_pressure_m)
    if ili_info:
        ili_info["Location 1 Pressure (bar)"] = round(pressure_loc1_bar, 2)
        ili_info["Location 2 Pressure (bar)"] = round(pressure_loc2_bar, 2)
        ili_info["Avg Pressure (bar)"] = round(avg_pressure_bar, 2)
        ili_info["Avg Pressure (m)"] = round(avg_pressure_m, 2)

    st.subheader("1. ملخص ميزان المياه")
    c1, c2, c3, c4, c5 = st.columns(5)
    c1.metric(
        "إجمالي الوارد (م³)",
        f"{wb['Total Inflow (m³)']:,.0f}" if wb.get("Total Inflow (m³)") is not None else "غير متاح",
    )
    c2.metric(
        "إجمالي المضخوخ (م³)",
        f"{wb['Total Pumped Water (m³)']:,.0f}" if wb.get("Total Pumped Water (m³)") is not None else "غير متاح",
    )
    c3.metric(
        "الفاقد غير المفسّر (م³)",
        f"{dist_loss_val:,.0f}" if dist_loss_val is not None else "غير متاح",
    )
    c4.metric(
        "نسبة الفاقد (NRW)",
        f"{wb['NRW Percentage (%)']:.2f}%" if wb.get("NRW Percentage (%)") is not None else "غير متاح",
        delta=f"{wb['Estimated Loss Cost (SAR)']:,.0f} ريال" if wb.get("Estimated Loss Cost (SAR)") is not None else None,
        delta_color="inverse",
    )
    c5.metric(
        "مؤشر ILI",
        f"{ili_info['ILI']}" if ili_info else "أدخل الطول والضغط",
        delta=f"{avg_pressure_bar:.2f} bar" if avg_pressure_bar > 0 else None,
    )

tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs([
    "🚨 أخطاء البيانات والشذوذ",
    "📉 انخفاض >30% وصفر مفاجئ",
    "🔔 إنذارات AMR وأعمار العدادات",
    "🗺️ توزيع المحطات (DMA)",
    "🏭 أكبر 10 عملاء والصفرية",
    "🤖 تقرير وكيل الذكاء الاصطناعي",
])

with tab1:
    if not results["outliers"].empty:
        st.error(f"تم رصد {len(results['outliers'])} قراءة شاذة في الدخول للمحطة الرئيسية (Flowmeter Inflows):")
        st.dataframe(results["outliers"], use_container_width=True)
    else:
        st.success("لم يتم رصد أي قفزات شاذة متطرفة في ورقة التدفق اليومي.")

    miss = results.get("missing_readings")
    if miss is not None and not miss.empty:
        st.warning(f"تم رصد **{len(miss)}** عداداً بقراءة فارغة (ليست صفراً):")
        st.dataframe(miss, use_container_width=True)

    neg = results.get("negative_consumption")
    if neg is not None and not neg.empty:
        st.error(f"تم رصد **{len(neg)}** عداداً بقيمة استهلاك سالبة:")
        st.dataframe(neg, use_container_width=True)

with tab2:
    st.subheader("1️⃣ صفر مفاجئ بعد استهلاك")
    sz = results.get("sudden_zeros")
    if sz is not None and not sz.empty:
        st.error(f"تم رصد **{len(sz)}** عداداً تحوّل فجأة إلى صفر بعد استهلاك.")
        st.dataframe(sz, use_container_width=True)
    else:
        st.success("لا توجد عدادات تحولت فجأة إلى صفر.")

    st.divider()
    st.subheader("2️⃣ انخفاض غير مبرر أكثر من 30%")
    cd = results.get("consumption_drops")
    if cd is not None and not cd.empty:
        st.warning(f"تم رصد **{len(cd)}** عداداً انخفض استهلاكها بأكثر من 30% (كمية متراجعة ≈ **{cd['Missing_Volume_Est (m³)'].sum():,.0f} م³**).")
        st.dataframe(cd, use_container_width=True)
    else:
        st.success("لا توجد انخفاضات حادة تتجاوز 30%.")

with tab3:
    st.subheader("إنذارات العدادات الذكية (AMR)")
    amr = results.get("amr_alarms")
    if amr is not None and not amr.empty:
        st.warning(f"تم رصد **{len(amr)}** ملاحظة/إنذار في ورقة AMR.")
        st.dataframe(amr, use_container_width=True)
    else:
        st.info("لا توجد إنذارات مسجلة في ورقة AMR.")

    st.divider()
    st.subheader("العدادات القديمة (عمرها 6 سنوات فأكثر — مرشحة للمعايرة/الاستبدال)")
    aging = results.get("aging_meters")
    if aging is not None and not aging.empty:
        st.info(f"عدد العدادات القديمة: **{len(aging)}** عداد.")
        st.dataframe(aging, use_container_width=True)
    else:
        st.success("لا توجد عدادات قديمة تتجاوز 6 سنوات في قائمة الاستبدال.")

    removed_df = results.get("removed_office_meters")
    if removed_df is not None and not removed_df.empty:
        with st.expander(f"🏢 العدادات المسحوبة / في المكتب / المستبدلة ({len(removed_df)} عداد)", expanded=False):
            st.dataframe(removed_df, use_container_width=True)

with tab4:
    st.subheader("توزيع استهلاك العملاء حسب محطات الضخ (Flow Diagram)")
    if not results["dma_summary"].empty:
        st.dataframe(results["dma_summary"], use_container_width=True)
        st.bar_chart(results["dma_summary"].set_index("Station_DMA")["Consumption_m3"])
    st.caption("جاهز لربط قراءات خرج Station 1 و Station 3 مباشرة لحساب فاقد كل منطقة منفردة.")
    unclassified = results.get("unclassified_meters")
    if unclassified is not None and not unclassified.empty:
        st.warning(f"تفاصيل العدادات غير المصنّفة ({len(unclassified)} عداد):")
        st.dataframe(unclassified[["Land No", "Customer Name", "Zone", "Total Consumption (m³)"]], use_container_width=True)

with tab5:
    if not results["top_clients"].empty:
        st.subheader("أكبر 10 عملاء استهلاكاً")
        st.dataframe(results["top_clients"], use_container_width=True)
    zeros = results["zero_meters"]
    st.subheader(f"إجمالي العدادات الصفرية ({len(zeros)})")
    if not zeros.empty:
        st.dataframe(zeros, use_container_width=True)

with tab6:
    if "ai_report" not in st.session_state:
        st.session_state["ai_report"] = ""

    if st.button("✨ تشغيل وكيل Gemini لتشخيص الفاقد", type="primary"):
        with st.spinner("جاري تحليل البيانات عبر وكيل Gemini (مع إعادة المحاولة التلقائية عند الضغط)..."):
            try:
                report_text, used_model = call_gemini_with_fallback(
                    api_key=gemini_api_key,
                    prompt=prompt,
                )
                st.session_state["ai_report"] = report_text
                st.success(f"تم توليد التقرير بنجاح باستخدام النموذج: `{used_model}`")
            except Exception as e:
                st.error(f"حدث خطأ أثناء الاتصال بوكيل Gemini: {e}")
            
    if st.session_state["ai_report"]:
        st.markdown(st.session_state["ai_report"])

st.divider()
excel_bytes = export_summary_excel(
    results,
    st.session_state.get("ai_report", "لم يتم تشغيل التقرير بعد."),
    ili_info=ili_info,
)
st.download_button(
    label="📥 تحميل تقرير الإكسل النظيف (ملخص شامل)",
    data=excel_bytes,
    file_name="JIC1_NRW_Summary_Report.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
