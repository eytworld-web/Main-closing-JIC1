import os
from google import genai


def generate_nrw_diagnosis(results, api_key=None):
    key = api_key or os.getenv("GEMINI_API_KEY")
    if not key:
        return "⚠️ لم يتم إدخال مفتاح GEMINI_API_KEY. أضفه في الشريط الجانبي أو في إعدادات Secrets."

    client = genai.Client(api_key=key)

    wb = results["water_balance"]
    outliers_txt = (
        results["outliers"].to_string(index=False)
        if not results["outliers"].empty
        else "لا توجد قيم شاذة متطرفة."
    )
    top_clients_txt = (
        results["top_clients"].to_string(index=False)
        if not results["top_clients"].empty
        else "غير متاح."
    )
    zero_count = len(results["zero_meters"])

    prompt = f"""
أنت مهندس خبير في تشغيل شبكات المياه الصناعية وتقليل فواقد المياه (NRW - Non-Revenue Water).
قم بتحليل نتائج الإغلاق الشهري التالية لمدينة جدة الصناعية الأولى (JIC1) واكتب تقريراً تنفيذياً موجزاً وعملياً باللغة العربية:

1) ميزان المياه:
{wb}

2) القيم الشاذة المكتشفة في التدفق اليومي (Flowmeter Inflows):
{outliers_txt}

3) أكبر 10 عملاء استهلاكاً:
{top_clients_txt}

4) عدد العدادات ذات الاستهلاك الصفري في ورقة Analysis:
{zero_count} عداد

المطلوب في تقريرك:
- **تشخيص نسبة الفاقد الحالية ({wb.get('NRW Percentage (%)', 'N/A')}%)**: هل هي ضمن النطاق الصحي للشبكات الصناعية أم تستدعي تدخلاً فورياً؟
- **التمييز بين الأسباب المحتملة**:
  - أخطاء البيانات (Data Errors) بناءً على القيم الشاذة أعلاه.
  - مخاطر الفاقد التجاري (Apparent Losses) المرتبطة بأكبر 10 عملاء والعدادات الصفرية.
  - احتمالات الفاقد الفيزيائي (Real Losses).
- **خطة عمل ميدانية مرتبة بالأولوية (3 إلى 5 نقاط)**: إجراءات مباشرة يمكن لفريق الصيانة والعدادات تنفيذها الأسبوع القادم (مثل معايرة عدادات كبار العملاء، تصحيح سجل يوم محدد، فحص العدادات الصفرية).
"""

    try:
        response = client.models.generate_content(
          model="gemini-3.5-flash-lite",
            contents=prompt,
        )
        return response.text
    except Exception as e:
        return f"حدث خطأ أثناء الاتصال بوكيل Gemini: {e}"
