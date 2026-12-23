import os
from google import genai


def generate_nrw_diagnosis(results, api_key=None, ili_info=None):
    key = api_key or os.getenv("GEMINI_API_KEY")
    if not key:
        return "⚠️ لم يتم إدخال مفتاح GEMINI_API_KEY. أضفه في الشريط الجانبي أو في إعدادات Secrets."

    client = genai.Client(api_key=key)

    wb = results["water_balance"]
    current_loss = wb.get("Distribution / Unknown Loss (m³)", 0)
    total_pumped = wb.get("Total Pumped Water (m³)", 1)
    current_nrw = wb.get("NRW Percentage (%)", 0)
    current_cost = wb.get("Estimated Loss Cost (SAR)", 0)
    implied_rate = (current_cost / current_loss) if current_loss > 0 and current_cost > 0 else 4.50

    outliers_txt = (
        results["outliers"].to_string(index=False)
        if results.get("outliers") is not None and not results["outliers"].empty
        else "لا توجد قيم شاذة متطرفة."
    )
    top_clients_txt = (
        results["top_clients"].to_string(index=False)
        if results.get("top_clients") is not None and not results["top_clients"].empty
        else "غير متاح."
    )
    dma_txt = (
        results["dma_summary"].to_string(index=False)
        if results.get("dma_summary") is not None and not results["dma_summary"].empty
        else "غير متاح."
    )
    amr_txt = (
        results["amr_alarms"].head(15).to_string(index=False)
        if results.get("amr_alarms") is not None and not results["amr_alarms"].empty
        else "لا توجد إنذارات مسجلة في ورقة AMR."
    )
    aging_count = len(results["aging_meters"]) if results.get("aging_meters") is not None else 0

    sz = results.get("sudden_zeros")
    if sz is not None and not sz.empty:
        sz_est_vol = sz["Prev_3M_Avg"].sum()
        sz_txt = sz.head(15).to_string(index=False) + f"\n(الإجمالي: {len(sz)} عداد | فاقد محتمل: {sz_est_vol:,.1f} م³)"
    else:
        sz_est_vol = 0
        sz_txt = "لا توجد حالات صفر مفاجئ بعد استهلاك."

    cd = results.get("consumption_drops")
    if cd is not None and not cd.empty:
        cd_est_vol = cd["Missing_Volume_Est (m³)"].sum()
        cd_txt = cd.head(15).to_string(index=False) + f"\n(الإجمالي: {len(cd)} عداد | كمية متناقصة: {cd_est_vol:,.1f} م³)"
    else:
        cd_est_vol = 0
        cd_txt = "لا توجد حالات تناقص حاد > 30%."

    total_recoverable_est = sz_est_vol + cd_est_vol
    new_loss_est = max(0, current_loss - total_recoverable_est)
    new_nrw_est = (new_loss_est / total_pumped * 100) if total_pumped > 0 else 0
    saving_sar_est = (current_loss - new_loss_est) * implied_rate

    prompt = f"""
أنت مهندس تشغيل وصيانة خبير في شبكات المياه الصناعية وتقليل فواقد المياه (NRW).
بنية الشبكة لمدينة جدة الصناعية الأولى (JIC1):
- المصادر: كنداسة (رئيسي) + المياه الوطنية (احتياطي) -> يصبّان في خزان الموقع الأول (Location 1 Tank).
- Location 1: محطة 1 تغذي (Housing, Phase 1, Phase 2, 3 North) | محطة 2 تغذي Location 2.
- Location 2: محطة 3 تغذي (3 South, Phase 4, Phase 5).
ملاحظة: ورقة Flowmeter Inflows تمثل كميات الدخول للمحطة الرئيسية.

### البيانات المستخرجة:
1) ميزان المياه: {wb} (سعر المتر المكعب الضمني ≈ {implied_rate:.2f} ريال/م³)
2) مؤشر ILI (إن توفر): {ili_info if ili_info else "لم تُدخل بيانات طول الشبكة/الضغط بعد"}
3) توزيع الاستهلاك حسب محطات الضخ (DMA):
{dma_txt}
4) القيم الشاذة في الدخول للمحطة الرئيسية (Flowmeter Inflows):
{outliers_txt}
5) حالات الوقوف المفاجئ (صفر بعد استهلاك):
{sz_txt}
6) حالات تناقص الاستهلاك غير المبرر (> 30%):
{cd_txt}
7) إنذارات العدادات الذكية (AMR - أعلى 15 حالة):
{amr_txt}
8) عدد العدادات القديمة (عمرها >= 6 سنوات في Replacement-MasterList): {aging_count} عداد
9) أكبر 10 عملاء استهلاكاً:
{top_clients_txt}
10) أرقام اختبار التوصيات (What-If):
- الفاقد الحالي: {current_loss:,.1f} م³ ({current_nrw:.2f}%)
- المحتمل استرداده من الصفر المفاجئ + التناقص >30%: {total_recoverable_est:,.1f} م³
- الفاقد المتوقع بعد التصحيح الكامل: ≈ {new_loss_est:,.1f} م³ ({new_nrw_est:.2f}%)
- الوفر المالي الشهري المتوقع: ≈ {saving_sar_est:,.0f} ريال

### المطلوب (التزم بالأقسام الأربعة مباشرة وبدون إنشائيات):
1. **التشخيص المباشر:** أين المشكلة بالضبط؟ سمِّ الأرض/المصنع/التاريخ بالرقم والاسم، ووضّح دور إنذارات `AMR` والعدادات القديمة.
2. **خطة العمل الميدانية (الأسبوع القادم):** قائمة مرقمة ومرتبة بالأعلى أثراً مالياً (`Land No` ← الإجراء المحدد).
3. **اختبار التوصيات (Before vs After):** جدول رقمي يقارن الوضع الحالي بسيناريو استرداد 50% وسيناريو 100%، وكم سيتبقى كفاقد فيزيائي حقيقي.
4. **التوصية الحاسمة:** سطران يحددان هل الأولوية الآن لفريق العدادات أم لفريق كشف التسربات الأرضية، ولماذا.
"""

    try:
        response = client.models.generate_content(
            model="gemini-3.5-flash-lite",
            contents=prompt,
        )
        return response.text
    except Exception as e:
        return f"حدث خطأ أثناء الاتصال بوكيل Gemini: {e}"
