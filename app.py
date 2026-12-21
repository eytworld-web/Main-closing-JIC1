import streamlit as st
from analyzer import analyze_jic1_workbook, export_summary_excel
from agent import generate_nrw_diagnosis

st.set_page_config(
    page_title="وكيل تحليل فواقد المياه - JIC1",
    page_icon="💧",
    layout="wide",
)

st.title("💧 وكيل تحليل فواقد المياه (NRW) — JIC1")
st.caption("ارفع ملف الإغلاق الشهري (Excel) لتحليل ميزان المياه، كشف الشذوذ، والحصول على تشخيص ذكي وخطة فحص ميدانية.")

with st.sidebar:
    st.header("الإعدادات")
    api_key = st.text_input(
        "مفتاح Gemini API",
        type="password",
        value=st.secrets.get("GEMINI_API_KEY", "") if hasattr(st, "secrets") else "",
        help="يمكنك وضعه هنا أو في Streamlit Cloud Secrets باسم GEMINI_API_KEY",
    )
    uploaded_file = st.file_uploader("ارفع ملف الإكسل (.xlsx)", type=["xlsx"])

if uploaded_file is None:
    st.info("👈 ابدأ برفع ملف الإكسل من القائمة الجانبية (مثل: `Main closing JIC1 30 Nov 2026.xlsx`).")
    st.stop()

with st.spinner("جاري قراءة الأوراق وتحليل البيانات..."):
    results = analyze_jic1_workbook(uploaded_file)

for w in results["warnings"]:
    st.warning(w)

wb = results["water_balance"]
if wb:
    st.subheader("1. ملخص ميزان المياه")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("إجمالي الوارد (م³)", f"{wb['Total Inflow (m³)']:,.0f}")
    c2.metric("إجمالي المضخوخ (م³)", f"{wb['Total Pumped Water (m³)']:,.0f}")
    c3.metric("الفاقد غير المفسّر (م³)", f"{wb['Distribution / Unknown Loss (m³)']:,.0f}")
    c4.metric("نسبة الفاقد (NRW)", f"{wb['NRW Percentage (%)']:.2f}%", delta=f"{wb['Estimated Loss Cost (SAR)']:,.0f} ريال", delta_color="inverse")

tab1, tab2, tab3, tab4 = st.tabs([
    "🚨 أخطاء البيانات والشذوذ",
    "🏭 أكبر 10 عملاء",
    "⏸️ العدادات الصفرية",
    "🤖 تقرير وكيل الذكاء الاصطناعي",
])

with tab1:
    if not results["outliers"].empty:
        st.error(f"تم رصد {len(results['outliers'])} قراءة شاذة يُرجّح أنها أخطاء إدخال بيانات:")
        st.dataframe(results["outliers"], use_container_width=True)
    else:
        st.success("لم يتم رصد أي قفزات شاذة متطرفة في ورقة التدفق اليومي.")

with tab2:
    if not results["top_clients"].empty:
        st.dataframe(results["top_clients"], use_container_width=True)
        st.bar_chart(
            results["top_clients"].set_index("Customer Name")["Total Consumption (m³)"]
        )

with tab3:
    zeros = results["zero_meters"]
    st.info(f"عدد العدادات ذات الاستهلاك الصفري: **{len(zeros)}**")
    if not zeros.empty:
        st.dataframe(zeros, use_container_width=True)

with tab4:
    if "ai_report" not in st.session_state:
        st.session_state["ai_report"] = ""

    if st.button("✨ تشغيل وكيل Gemini لتشخيص الفاقد", type="primary"):
        with st.spinner("الوكيل يحلل البيانات ويكتب التوصيات..."):
            st.session_state["ai_report"] = generate_nrw_diagnosis(results, api_key=api_key)

    if st.session_state["ai_report"]:
        st.markdown(st.session_state["ai_report"])

st.divider()
excel_bytes = export_summary_excel(results, st.session_state.get("ai_report", "لم يتم تشغيل التقرير بعد."))
st.download_button(
    label="📥 تحميل تقرير الإكسل النظيف (ملخص منظم للإدارة)",
    data=excel_bytes,
    file_name="JIC1_NRW_Summary_Report.xlsx",
    mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)
